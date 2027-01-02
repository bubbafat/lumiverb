"""The port iPhones send to by themselves, on an install whose nginx is lumiverb-server run's (a Mac's: lifecycle/
network.py). Elsewhere there's none, and with the app closed they send only what fits in one request to the ordinary
address (routers/phone_backup.py `background_limit`)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from src.server.config import get_settings
from src.server.lifecycle import network

logger = logging.getLogger(__name__)


def here() -> bool:
    """This install's nginx takes where it listens from network.py."""
    settings = get_settings()
    return settings.web_port > 0 and network.managed(Path(settings.data_dir), settings.nginx_config)


def _at() -> network.Ports:
    settings = get_settings()
    return network.ports(Path(settings.data_dir),
                         network.default_ports(settings.web_port, settings.web_tls_port, settings.web_phones_port))


def https() -> bool | None:
    """Other devices are served HTTPS, which a phone needs; None where that isn't known here."""
    return network.choice(Path(get_settings().data_dir)).https_for_others if here() else None


def port() -> int | None:
    """Where iOS sends by itself, or None: there's no such port, or it isn't open."""
    if not https() or not network.phones_on(Path(get_settings().data_dir)):
        return None
    return _at().phones


def want(wanted: bool) -> None:
    """Open it, or close it: run does within seconds. Where it can't be, said in the log: with the app closed, phones
    then send only what fits in one request."""
    if not here():
        return
    settings = get_settings()
    env = {"API_PORT": os.environ.get("API_PORT", ""), "CONTROL_PLANE_DATABASE_URL": settings.control_plane_database_url}
    if why := network.want_phones(Path(settings.data_dir), env, _at(), wanted):
        logger.warning("Phone backup: %s: %s", why, network.WITHOUT_PHONES_PORT)
