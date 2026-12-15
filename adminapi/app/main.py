import os
from typing import Literal
import requests
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app import netbox_client
from app.securite import exiger_admin, exiger_lecture, exiger_webhook

app = FastAPI(title="API d'administration de conteneurs")

DOCKER_API_URL = os.environ.get("DOCKER_API_URL", "http://127.0.0.1:2375").rstrip("/")
ETIQUETTE = "adminapi.managed"
remediations_total = 0


class ConteneurACreer(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,30}$")
    image: Literal["nginx:alpine", "redis:alpine", "httpd:alpine"]


class Alerte(BaseModel):
    alert: Literal["container_down"]
    container: str = Field(pattern=r"^[a-z][a-z0-9-]{1,30}$")


@app.get("/health", summary="Vérifie l'état de santé de l'API")
def health():
    return {"status": "ok"}


@app.get(
    "/containers",
    summary="Liste les conteneurs gérés",
    dependencies=[Depends(exiger_lecture)],
    responses={
        401: {"description": "Token absent ou inconnu"},
        502: {"description": "API Docker injoignable"},
    },
)
def lister_containers():
    try:
        res = requests.get(f"{DOCKER_API_URL}/containers/json?all=true", timeout=5)
        res.raise_for_status()
        containers = res.json()
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur de connexion à l'API Docker")

    resultat = []
    for c in containers:
        labels = c.get("Labels") or {}
        if labels.get(ETIQUETTE) == "true":
            nom = c["Names"][0].lstrip("/") if c.get("Names") else c["Id"][:12]
            resultat.append({
                "id": c["Id"],
                "name": nom,
                "image": c.get("Image", ""),
                "state": c.get("State", "")
            })
    return resultat


@app.get(
    "/containers/{id}",
    summary="Affiche le détail d'un conteneur géré",
    dependencies=[Depends(exiger_lecture)],
    responses={
        401: {"description": "Token absent ou inconnu"},
        404: {"description": "Conteneur inconnu ou non géré"},
        502: {"description": "API Docker injoignable"},
    },
)
def detail_container(id: str):
    """Sert aussi de fonction de vérification pour les autres routes."""
    try:
        res = requests.get(f"{DOCKER_API_URL}/containers/{id}/json", timeout=5)
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur de connexion à l'API Docker")

    if res.status_code == 404:
        raise HTTPException(status_code=404, detail="Conteneur inconnu")

    detail = res.json()
    labels = detail.get("Config", {}).get("Labels") or {}

    # Si le conteneur n'a pas le label, le contrat exige 404 (traité comme inexistant)
    if labels.get(ETIQUETTE) != "true":
        raise HTTPException(status_code=404, detail="Conteneur non géré par l'API")

    return {
        "id": detail["Id"],
        "name": detail.get("Name", "").lstrip("/"),
        "image": detail.get("Config", {}).get("Image", ""),
        "state": detail.get("State", {}).get("Status", "")
    }


# --- POST /containers
@app.post(
    "/containers",
    status_code=201,
    summary="Crée et démarre un conteneur géré",
    dependencies=[Depends(exiger_admin)],
    responses={
        401: {"description": "Token absent ou inconnu"},
        403: {"description": "Action réservée au rôle admin"},
        404: {"description": "Image absente de la machine"},
        409: {"description": "Nom déjà utilisé"},
        502: {"description": "Erreur Docker ou NetBox"},
    },
)
def creer_container(data: ConteneurACreer):
    try:
        res = requests.post(
            f"{DOCKER_API_URL}/containers/create",
            params={"name": data.name},
            json={"Image": data.image, "Labels": {ETIQUETTE: "true"}},
            timeout=10,
        )
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur de connexion à l'API Docker")

    # 409 si le nom est déjà utilisé
    if res.status_code == 409:
        raise HTTPException(status_code=409, detail="Nom déjà utilisé")
    if res.status_code == 404:
        raise HTTPException(status_code=404, detail="Image absente de la machine")
    if res.status_code != 201:
        raise HTTPException(status_code=502, detail="Erreur lors de la création du conteneur")

    ident = res.json()["Id"]

    try:
        res_start = requests.post(f"{DOCKER_API_URL}/containers/{ident}/start", timeout=10)
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur de connexion à l'API Docker")

    if res_start.status_code not in (204, 304):
        raise HTTPException(status_code=502, detail="Erreur lors du démarrage du conteneur")

    # Compensation : si NetBox échoue, on supprime le conteneur créé
    try:
        netbox_client.creer_vm(data.name)
    except HTTPException:
        try:
            requests.delete(f"{DOCKER_API_URL}/containers/{ident}", params={"force": "true"}, timeout=30)
        except requests.RequestException:
            pass
        raise

    return detail_container(ident)


# --- POST /containers/{id}/stop
@app.post(
    "/containers/{id}/stop",
    summary="Arrête un conteneur géré",
    dependencies=[Depends(exiger_admin)],
    responses={
        401: {"description": "Token absent ou inconnu"},
        403: {"description": "Action réservée au rôle admin"},
        404: {"description": "Conteneur inconnu ou non géré"},
        409: {"description": "Conteneur déjà arrêté"},
        502: {"description": "Erreur Docker ou NetBox"},
    },
)
def arreter_container(id: str):
    conteneur = detail_container(id)

    try:
        res = requests.post(f"{DOCKER_API_URL}/containers/{id}/stop", params={"t": 2}, timeout=30)
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur de connexion à l'API Docker")

    if res.status_code == 304:
        raise HTTPException(status_code=409, detail="Conteneur déjà arrêté")
    if res.status_code == 404:
        raise HTTPException(status_code=404, detail="Conteneur inconnu")
    if res.status_code != 204:
        raise HTTPException(status_code=502, detail="Erreur lors de l'arrêt du conteneur")

    netbox_client.changer_statut_vm(conteneur["name"], "offline")
    return detail_container(id)


# --- POST /containers/{id}/start
@app.post(
    "/containers/{id}/start",
    summary="Démarre un conteneur géré",
    dependencies=[Depends(exiger_admin)],
    responses={
        401: {"description": "Token absent ou inconnu"},
        403: {"description": "Action réservée au rôle admin"},
        404: {"description": "Conteneur inconnu ou non géré"},
        409: {"description": "Conteneur déjà démarré"},
        502: {"description": "Erreur Docker ou NetBox"},
    },
)
def demarrer_container(id: str):
    conteneur = detail_container(id)

    try:
        res = requests.post(f"{DOCKER_API_URL}/containers/{id}/start", timeout=10)
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur de connexion à l'API Docker")

    if res.status_code == 304:
        raise HTTPException(status_code=409, detail="Conteneur déjà démarré")
    if res.status_code == 404:
        raise HTTPException(status_code=404, detail="Conteneur inconnu")
    if res.status_code != 204:
        raise HTTPException(status_code=502, detail="Erreur lors du démarrage du conteneur")

    netbox_client.changer_statut_vm(conteneur["name"], "active")
    return detail_container(id)


# --- DELETE /containers/{id}
@app.delete(
    "/containers/{id}",
    status_code=204,
    summary="Supprime un conteneur géré",
    dependencies=[Depends(exiger_admin)],
    responses={
        401: {"description": "Token absent ou inconnu"},
        403: {"description": "Action réservée au rôle admin"},
        404: {"description": "Conteneur inconnu ou non géré"},
        502: {"description": "Erreur Docker ou NetBox"},
    },
)
def supprimer_container(id: str):
    conteneur = detail_container(id)

    try:
        res = requests.delete(f"{DOCKER_API_URL}/containers/{id}", params={"force": "true"}, timeout=30)
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur de connexion à l'API Docker")

    if res.status_code == 404:
        raise HTTPException(status_code=404, detail="Conteneur inconnu")
    if res.status_code != 204:
        raise HTTPException(status_code=502, detail="Erreur lors de la suppression")

    netbox_client.supprimer_vm(conteneur["name"])
    return Response(status_code=204)


# --- POST /webhooks/alerts
@app.post(
    "/webhooks/alerts",
    status_code=202,
    summary="Reçoit une alerte et redémarre le conteneur",
    dependencies=[Depends(exiger_webhook)],
    responses={
        401: {"description": "Secret webhook absent ou invalide"},
        404: {"description": "Conteneur inconnu ou non géré"},
        502: {"description": "Erreur Docker ou NetBox"},
    },
)
def recevoir_alerte(alerte: Alerte):
    global remediations_total
    conteneur = detail_container(alerte.container)

    if conteneur["state"] == "running":
        return {"status": "ignored", "container": conteneur["name"]}

    try:
        res = requests.post(
            f"{DOCKER_API_URL}/containers/{conteneur['id']}/restart",
            params={"t": 2},
            timeout=30,
        )
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur de connexion à l'API Docker")

    if res.status_code == 404:
        raise HTTPException(status_code=404, detail="Conteneur inconnu")
    if res.status_code != 204:
        raise HTTPException(status_code=502, detail="Erreur lors du redémarrage du conteneur")

    remediations_total += 1
    netbox_client.changer_statut_vm(conteneur["name"], "active")
    return {"status": "restarted", "container": conteneur["name"]}


# --- GET /metrics
@app.get(
    "/metrics",
    response_class=PlainTextResponse,
    summary="Expose les métriques au format Prometheus",
    responses={502: {"description": "API Docker injoignable"}},
)
def metriques():
    containers = lister_containers()
    compteurs = {"running": 0, "exited": 0}
    for c in containers:
        etat = c["state"]
        compteurs[etat] = compteurs.get(etat, 0) + 1

    lignes = [
        "# HELP adminapi_containers Nombre de conteneurs gérés par état",
        "# TYPE adminapi_containers gauge",
    ]
    for etat, nombre in compteurs.items():
        lignes.append(f'adminapi_containers{{state="{etat}"}} {nombre}')
    lignes.extend([
        "# HELP adminapi_remediations_total Nombre total de remédiations déclenchées par webhook",
        "# TYPE adminapi_remediations_total counter",
        f"adminapi_remediations_total {remediations_total}",
    ])
    return "\n".join(lignes) + "\n"