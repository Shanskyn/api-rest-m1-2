import os
import requests
from dotenv import load_dotenv
from fastapi import HTTPException

load_dotenv()

NETBOX_URL = os.environ.get("NETBOX_URL", "http://127.0.0.1:8080").rstrip("/")
NETBOX_TOKEN = os.environ["NETBOX_TOKEN"]
CLUSTER = "docker-local"

session = requests.Session()
session.headers.update({
    "Authorization": f"Bearer {NETBOX_TOKEN}",
    "Accept": "application/json",
    "Content-Type": "application/json",
})

_id_cluster: int | None = None


def _base() -> str:
    return f"{NETBOX_URL}/api/virtualization"


def id_cluster_docker() -> int:
    global _id_cluster
    if _id_cluster is not None:
        return _id_cluster
    try:
        res = session.get(f"{_base()}/clusters/", params={"name": CLUSTER}, timeout=10)
        res.raise_for_status()
        resultats = res.json()["results"]
    except (requests.RequestException, KeyError, ValueError):
        raise HTTPException(status_code=502, detail="Erreur de connexion à NetBox")

    if not resultats:
        raise HTTPException(status_code=502, detail=f"Cluster {CLUSTER} introuvable dans NetBox")

    _id_cluster = resultats[0]["id"]
    return _id_cluster


def trouver_vm(nom: str) -> dict | None:
    id_cluster = id_cluster_docker()
    try:
        res = session.get(
            f"{_base()}/virtual-machines/",
            params={"name": nom, "cluster_id": id_cluster},
            timeout=10,
        )
        res.raise_for_status()
        resultats = res.json()["results"]
    except (requests.RequestException, KeyError, ValueError):
        raise HTTPException(status_code=502, detail="Erreur lors de la lecture NetBox")
    return resultats[0] if resultats else None


def creer_vm(nom: str) -> None:
    id_cluster = id_cluster_docker()
    try:
        res = session.post(
            f"{_base()}/virtual-machines/",
            json={"name": nom, "cluster": id_cluster, "status": "active"},
            timeout=10,
        )
        res.raise_for_status()
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur lors de la création dans NetBox")


def changer_statut_vm(nom: str, statut: str) -> None:
    vm = trouver_vm(nom)
    if vm is None:
        return
    try:
        res = session.patch(
            f"{_base()}/virtual-machines/{vm['id']}/",
            json={"status": statut},
            timeout=10,
        )
        res.raise_for_status()
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur lors de la mise à jour dans NetBox")


def supprimer_vm(nom: str) -> None:
    vm = trouver_vm(nom)
    if vm is None:
        return
    try:
        res = session.delete(f"{_base()}/virtual-machines/{vm['id']}/", timeout=10)
        res.raise_for_status()
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Erreur lors de la suppression dans NetBox")
