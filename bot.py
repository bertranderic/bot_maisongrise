#!/usr/bin/env python3
"""
Bot Mastodon — Programmation de jeux amateurs / indés.

Recherche des posts récents autour de la création de jeux amateurs
(Godot, Pygame, PICO-8, devlogs, gamedev...) et les booste automatiquement
tout en respectant l'étiquette du Fédiverse (#nobot, anti-spam, limite par auteur).

Aucune dépendance externe requise (bibliothèque standard Python 3.8+).
"""

from __future__ import annotations

import argparse
from collections import Counter
import html
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
DEFAULT_STATE_PATH = BASE_DIR / "state.json"
DEFAULT_ENV_PATH = BASE_DIR / ".env"

USER_AGENT = "JeMangeDuCode-GameDevBot/1.0 (+https://github.com/)"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("mastodon_gamedev_bot")


def load_dotenv(env_path: Path = DEFAULT_ENV_PATH) -> None:
    """Charge un fichier .env simple sans dépendance externe."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp_path.replace(path)


def strip_html(raw_html: str) -> str:
    """Convertit le contenu HTML d'un post Mastodon en texte brut lisible."""
    text = re.sub(r"<br\s*/?>", "\n", raw_html or "", flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def parse_iso_datetime(value: str) -> datetime:
    """Parse une date ISO-8601 Mastodon (compatible Python 3.8+)."""
    normalized = value.strip().replace("Z", "+00:00")
    # Normalise les fractions de secondes sur 6 chiffres pour compatibilité Python 3.8-3.10
    normalized = re.sub(
        r"\.(\d+)(?=[+-]\d{2}:\d{2}$|$)",
        lambda m: "." + m.group(1)[:6].ljust(6, "0"),
        normalized,
    )
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class MastodonClient:
    """Client léger pour l'API REST v1 de Mastodon (stdlib uniquement)."""

    def __init__(self, instance_url: str, access_token: str, timeout: int = 20) -> None:
        url = instance_url.strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        self.instance_url = url
        self.access_token = access_token.strip()
        self.timeout = timeout

    def _request(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.instance_url}{endpoint}"
        if params:
            query = urllib.parse.urlencode(params, doseq=True)
            url = f"{url}?{query}"

        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }

        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 429:
                retry_after = exc.headers.get("Retry-After", "60")
                raise RuntimeError(
                    f"Rate limit Mastodon atteint (HTTP 429). Réessayer dans {retry_after}s."
                ) from exc
            raise RuntimeError(
                f"Erreur API Mastodon HTTP {exc.code} sur {endpoint}: {body[:300]}"
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Impossible de joindre l'instance {self.instance_url}: {exc.reason}"
            ) from exc

    def verify_credentials(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/accounts/verify_credentials")

    def get_tag_timeline(
        self,
        hashtag: str,
        limit: int = 30,
        local: bool = False,
        only_media: bool = False,
        remote_instance: str | None = None,
    ) -> list[dict[str, Any]]:
        clean_tag = hashtag.lstrip("#").strip()
        encoded_tag = urllib.parse.quote(clean_tag, safe="")
        params: dict[str, Any] = {
            "limit": min(max(limit, 1), 40),
            "local": str(local).lower(),
        }
        if only_media:
            params["only_media"] = "true"

        if remote_instance:
            return self._public_get(
                remote_instance, f"/api/v1/timelines/tag/{encoded_tag}", params=params
            )

        result = self._request("GET", f"/api/v1/timelines/tag/{encoded_tag}", params=params)
        return result if isinstance(result, list) else []

    def _public_get(
        self,
        instance_url: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Requête GET publique sans token (pour lire une instance distante en sécurité)."""
        base = instance_url.strip().rstrip("/")
        if not base.startswith(("http://", "https://")):
            base = f"https://{base}"
        url = f"{base}{endpoint}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                data = json.loads(raw) if raw else []
                return data if isinstance(data, list) else []
        except (urllib.error.HTTPError, urllib.error.URLError) as exc:
            raise RuntimeError(f"Erreur lecture publique sur {base}: {exc}") from exc

    def resolve_remote_status_id(self, status_url: str) -> str | None:
        """Résout un post distant sur l'instance locale afin d'obtenir son ID local à booster."""
        data = self._request(
            "GET",
            "/api/v2/search",
            params={"q": status_url, "type": "statuses", "resolve": "true", "limit": 1},
        )
        statuses = data.get("statuses") if isinstance(data, dict) else None
        if statuses and isinstance(statuses, list):
            return str(statuses[0]["id"])
        return None

    def boost_status(self, status_id: str, visibility: str = "public") -> dict[str, Any]:
        return self._request(
            "POST",
            f"/api/v1/statuses/{urllib.parse.quote(str(status_id), safe='')}/reblog",
            json_body={"visibility": visibility},
        )


def has_nobot_optout(status: dict[str, Any]) -> bool:
    """Vérifie si l'auteur ou le post demande à ne pas être repris par des bots."""
    optout_markers = ("#nobot", "nobot", "#noindex", "noindex")

    tags = {t.get("name", "").lower() for t in status.get("tags", [])}
    if "nobot" in tags or "noindex" in tags:
        return True

    post_text = strip_html(status.get("content", "")).lower()
    if "#nobot" in post_text or "#noindex" in post_text:
        return True

    account = status.get("account") or {}
    bio_text = strip_html(account.get("note", "")).lower()
    if any(marker in bio_text for marker in optout_markers):
        return True

    for field in account.get("fields", []):
        combined = f"{field.get('name', '')} {strip_html(field.get('value', ''))}".lower()
        if any(marker in combined for marker in optout_markers):
            return True

    return False


def is_eligible_status(
    status: dict[str, Any],
    bot_account_id: str,
    bot_account_url: str,
    is_remote_source: bool,
    config: dict[str, Any],
    boosted_uris: set[str],
    author_last_boost: dict[str, str],
    now: datetime,
) -> tuple[bool, str]:
    """Applique les filtres de qualité et d'étiquette Fediverse à un post."""
    # Ignorer les boosts déjà existants et les réponses
    if status.get("reblog") is not None:
        return False, "déjà un boost"
    if status.get("in_reply_to_id") is not None:
        return False, "réponse"
    if status.get("reblogged"):
        return False, "déjà boosté sur le compte"

    # Uniquement les posts publics
    if status.get("visibility") != "public":
        return False, f"visibilité={status.get('visibility')}"

    # Ne pas booster ses propres posts (comparaison sûre même entre instances)
    account = status.get("account") or {}
    account_id = str(account.get("id", ""))
    account_acct = (account.get("acct") or "").lower()
    account_url = (account.get("url") or "").rstrip("/").lower()
    if (not is_remote_source and account_id == str(bot_account_id)) or (
        bot_account_url and account_url == bot_account_url
    ):
        return False, "post du bot lui-même"

    # Comptes bloqués / ignorés dans la config
    blocked_accounts = {a.lower().lstrip("@") for a in config.get("blocked_accounts", [])}
    if account_acct in blocked_accounts or account.get("username", "").lower() in blocked_accounts:
        return False, "compte ignoré"

    # Respecter #nobot / comptes bots
    if config.get("skip_bots", True) and account.get("bot"):
        return False, "compte bot"
    if has_nobot_optout(status):
        return False, "opt-out #nobot"

    # Déduplication par URI (plus fiable que l'ID entre instances)
    uri = status.get("uri") or status.get("url") or str(status.get("id"))
    if uri in boosted_uris:
        return False, "déjà dans state.json"

    # Âge maximal du post
    max_age_hours = float(config.get("max_post_age_hours", 48))
    try:
        created_at = parse_iso_datetime(status["created_at"])
        if now - created_at > timedelta(hours=max_age_hours):
            return False, "post trop ancien"
    except (KeyError, ValueError):
        return False, "date invalide"

    # Cooldown par auteur (clé par URL de profil pour éviter les collisions entre instances)
    author_key = account_url or account_acct
    author_cooldown_hours = float(config.get("author_cooldown_hours", 24))
    last_ts = author_last_boost.get(author_key)
    if last_ts:
        try:
            if now - parse_iso_datetime(last_ts) < timedelta(hours=author_cooldown_hours):
                return False, "cooldown auteur actif"
        except ValueError:
            pass

    # Contenu sensible / NSFW
    if config.get("skip_sensitive", True) and status.get("sensitive"):
        return False, "contenu sensible"

    # Filtrage par langue (si configuré)
    allowed_languages = [lang.lower() for lang in config.get("languages", []) if lang]
    post_lang = (status.get("language") or "").lower()
    strict_language = bool(config.get("strict_language", False))
    if allowed_languages:
        if post_lang:
            if post_lang not in allowed_languages:
                return False, f"langue={post_lang}"
        elif strict_language:
            return False, "langue non renseignée"

    # Médias requis / filtrage par type de média (ex: ["image"] ou ["image", "gifv", "video"])
    media = status.get("media_attachments") or []
    allowed_media_types = {m.lower() for m in config.get("allowed_media_types", []) if m}
    if config.get("require_media", False):
        if not media:
            return False, "aucun média"
        if allowed_media_types and not any(
            (m.get("type") or "").lower() in allowed_media_types for m in media
        ):
            return False, "type de média non autorisé"

    # Hashtags ou mots-clés bloqués (spam, crypto, etc.)
    post_tags = {t.get("name", "").lower() for t in status.get("tags", [])}
    blocked_tags = {t.lower().lstrip("#") for t in config.get("blocked_hashtags", [])}
    if post_tags & blocked_tags:
        return False, f"hashtag bloqué ({', '.join(sorted(post_tags & blocked_tags))})"

    plain_text = strip_html(status.get("content", ""))
    lower_text = f"{status.get('spoiler_text', '')} {plain_text}".lower()

    # Trop de hashtags = souvent du spam promotionnel
    max_hashtags = int(config.get("max_hashtags_per_post", 8))
    if len(post_tags) > max_hashtags:
        return False, f"trop de hashtags ({len(post_tags)})"

    blocked_keywords = [kw.lower() for kw in config.get("blocked_keywords", []) if kw]
    for kw in blocked_keywords:
        if kw in lower_text:
            return False, f"mot-clé bloqué ({kw})"

    # Longueur minimale du texte (hors espaces)
    min_chars = int(config.get("min_text_length", 20))
    if len(plain_text) < min_chars:
        return False, "texte trop court"

    return True, "ok"


def score_status(status: dict[str, Any], config: dict[str, Any]) -> float:
    """Attribue un score de pertinence pour choisir les meilleurs posts gamedev amateurs."""
    score = 0.0
    plain_text = strip_html(status.get("content", "")).lower()
    post_tags = {t.get("name", "").lower() for t in status.get("tags", [])}

    # Bonus si le post contient des captures d'écran / vidéos / GIFs du jeu
    media = status.get("media_attachments") or []
    if media:
        score += 4.0
        if any(m.get("type") in ("gifv", "video") for m in media):
            score += 2.0

    # Bonus pour les mots-clés de programmation / moteurs / devlogs amateurs
    bonus_keywords = [kw.lower() for kw in config.get("bonus_keywords", [])]
    matched_bonus = sum(1 for kw in bonus_keywords if kw in plain_text or kw in post_tags)
    score += min(matched_bonus * 1.5, 6.0)

    # Bonus léger pour les posts en français si on anime une communauté FR
    preferred_lang = (config.get("prefer_language") or "").lower()
    if preferred_lang and (status.get("language") or "").lower() == preferred_lang:
        score += 3.0

    # Bonus léger d'engagement sans écraser les petits créateurs amateurs
    favourites = int(status.get("favourites_count", 0))
    reblogs = int(status.get("reblogs_count", 0))
    score += min(favourites * 0.25 + reblogs * 0.35, 3.0)

    # Bonus si le post a un texte descriptif de qualité (devlog)
    if len(plain_text) >= 80:
        score += 1.0

    return score


def prune_state(state: dict[str, Any], keep_days: int = 30) -> None:
    """Nettoie les entrées anciennes de state.json pour éviter qu'il ne grossisse indéfiniment."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=keep_days)

    boosted_map: dict[str, str] = state.get("boosted", {})
    state["boosted"] = {
        uri: ts
        for uri, ts in boosted_map.items()
        if _is_after(ts, cutoff)
    }

    authors_map: dict[str, str] = state.get("authors", {})
    state["authors"] = {
        acct: ts
        for acct, ts in authors_map.items()
        if _is_after(ts, cutoff)
    }


def _is_after(ts: str, cutoff: datetime) -> bool:
    try:
        return parse_iso_datetime(ts) >= cutoff
    except ValueError:
        return False


def run_once(
    client: MastodonClient,
    config: dict[str, Any],
    state_path: Path,
    dry_run: bool = False,
) -> int:
    """Exécute un cycle de recherche et de boost. Retourne le nombre de posts boostés."""
    me = client.verify_credentials()
    bot_id = str(me["id"])
    bot_acct = me.get("acct") or me.get("username")
    bot_url = (me.get("url") or "").rstrip("/").lower()
    logger.info("Connecté en tant que @%s sur %s", bot_acct, client.instance_url)

    state = load_json(state_path, {"boosted": {}, "authors": {}})
    prune_state(state, keep_days=int(config.get("state_retention_days", 30)))

    boosted_uris = set(state.get("boosted", {}).keys())
    author_last_boost: dict[str, str] = state.get("authors", {})
    now = datetime.now(timezone.utc)

    hashtags: list[str] = config.get("hashtags", ["gamedev", "indiedev", "godot", "pygame"])
    per_tag_limit = int(config.get("posts_per_hashtag", 25))
    local_only = bool(config.get("local_only", False))
    require_media = bool(config.get("require_media", False))

    candidates_by_uri: dict[str, dict[str, Any]] = {}
    rejection_reasons: Counter[str] = Counter()
    seen_uris: set[str] = set()
    remote_instances: list[str] = [
        inst.strip().rstrip("/")
        for inst in config.get("source_instances", [])
        if inst and inst.strip()
    ]
    # On interroge toujours son instance locale, puis éventuellement des instances sources
    sources: list[str | None] = [None] + [
        inst for inst in remote_instances if inst.rstrip("/") != client.instance_url.rstrip("/")
    ]

    for source in sources:
        source_label = source or client.instance_url
        for tag in hashtags:
            try:
                statuses = client.get_tag_timeline(
                    hashtag=tag,
                    limit=per_tag_limit,
                    local=local_only,
                    only_media=require_media,
                    remote_instance=source,
                )
                logger.info(
                    "[%s] #%s : %d posts récupérés",
                    source_label,
                    tag.lstrip("#"),
                    len(statuses),
                )
            except RuntimeError as exc:
                logger.warning("Échec sur %s #%s : %s", source_label, tag.lstrip("#"), exc)
                continue

            for status in statuses:
                uri = status.get("uri") or status.get("url") or str(status.get("id"))
                if uri in seen_uris:
                    continue
                seen_uris.add(uri)
                eligible, reason = is_eligible_status(
                    status=status,
                    bot_account_id=bot_id,
                    bot_account_url=bot_url,
                    is_remote_source=source is not None,
                    config=config,
                    boosted_uris=boosted_uris,
                    author_last_boost=author_last_boost,
                    now=now,
                )
                if eligible:
                    # Marque si le post vient d'une instance distante (résolution locale requise)
                    status["_is_remote_source"] = source is not None
                    candidates_by_uri[uri] = status
                else:
                    rejection_reasons[reason] += 1

            # Petite pause courtoise entre requêtes API
            time.sleep(0.5)

    if rejection_reasons:
        summary = ", ".join(f"{r}: {c}" for r, c in rejection_reasons.most_common(6))
        logger.info("Résumé des filtres (%d posts uniques analysés) : %s", len(seen_uris), summary)

    if not candidates_by_uri:
        logger.info("Aucun nouveau post éligible trouvé lors de ce cycle.")
        return 0

    ranked = sorted(
        candidates_by_uri.values(),
        key=lambda s: (score_status(s, config), s.get("created_at", "")),
        reverse=True,
    )

    max_boosts = int(config.get("max_boosts_per_run", 3))
    boosted_count = 0
    authors_boosted_this_run: set[str] = set()

    for status in ranked:
        if boosted_count >= max_boosts:
            break

        account = status.get("account") or {}
        acct = (account.get("acct") or "").lower()
        author_key = (account.get("url") or "").rstrip("/").lower() or acct
        if author_key in authors_boosted_this_run:
            continue

        uri = status.get("uri") or status.get("url") or str(status.get("id"))
        url = status.get("url") or uri
        preview = strip_html(status.get("content", "")).replace("\n", " ")[:120]
        score = score_status(status, config)

        if dry_run:
            logger.info(
                "[DRY-RUN] Boost prévu (score=%.1f) | @%s | %s | %s",
                score,
                acct,
                preview,
                url,
            )
            boosted_count += 1
            authors_boosted_this_run.add(author_key)
            continue

        try:
            target_id = str(status["id"])
            if status.get("_is_remote_source"):
                resolved_id = client.resolve_remote_status_id(url)
                if not resolved_id:
                    logger.warning("Impossible de résoudre le post distant %s sur ton instance.", url)
                    continue
                target_id = resolved_id

            client.boost_status(target_id)
            ts = datetime.now(timezone.utc).isoformat()
            state.setdefault("boosted", {})[uri] = ts
            state.setdefault("authors", {})[author_key] = ts
            boosted_uris.add(uri)
            authors_boosted_this_run.add(author_key)
            boosted_count += 1
            logger.info(
                "Boosté (score=%.1f) | @%s | %s | %s",
                score,
                acct,
                preview,
                url,
            )
            time.sleep(1.0)
        except RuntimeError as exc:
            logger.error("Impossible de booster %s : %s", url, exc)

    if not dry_run and boosted_count > 0:
        save_json(state_path, state)

    logger.info("Cycle terminé : %d post(s) %s.", boosted_count, "simulés" if dry_run else "boostés")
    return boosted_count


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Bot Mastodon qui trouve et booste des posts de programmation de jeux amateurs."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Chemin vers le fichier config.json (défaut: config.json)",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=DEFAULT_STATE_PATH,
        help="Chemin vers le fichier state.json (défaut: state.json)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simule les boosts sans rien publier sur Mastodon.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Vérifie uniquement la connexion au compte Mastodon puis quitte.",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Exécute le bot en continu selon interval_minutes dans config.json.",
    )
    args = parser.parse_args()

    load_dotenv()

    instance = os.environ.get("MASTODON_INSTANCE", "").strip()
    token = os.environ.get("MASTODON_ACCESS_TOKEN", "").strip()

    if not instance or not token:
        logger.error(
            "Variables manquantes : définissez MASTODON_INSTANCE et MASTODON_ACCESS_TOKEN "
            "(dans un fichier .env ou dans les variables d'environnement)."
        )
        return 1

    config = load_json(args.config, {})
    client = MastodonClient(instance_url=instance, access_token=token)

    if args.check:
        try:
            me = client.verify_credentials()
            logger.info(
                "Connexion réussie ! Compte : @%s (%s) — bot=%s — abonnés=%s",
                me.get("acct"),
                me.get("display_name") or me.get("username"),
                me.get("bot"),
                me.get("followers_count"),
            )
            return 0
        except RuntimeError as exc:
            logger.error("%s", exc)
            return 1

    if not args.loop:
        try:
            run_once(client, config, args.state, dry_run=args.dry_run)
            return 0
        except RuntimeError as exc:
            logger.error("%s", exc)
            return 1

    interval_minutes = max(5, int(config.get("interval_minutes", 30)))
    logger.info("Mode continu activé (intervalle : %d minutes). Ctrl+C pour arrêter.", interval_minutes)
    while True:
        try:
            run_once(client, config, args.state, dry_run=args.dry_run)
        except RuntimeError as exc:
            logger.error("Erreur durant le cycle : %s", exc)
        except KeyboardInterrupt:
            logger.info("Arrêt du bot demandé.")
            return 0

        try:
            time.sleep(interval_minutes * 60)
        except KeyboardInterrupt:
            logger.info("Arrêt du bot demandé.")
            return 0


if __name__ == "__main__":
    sys.exit(main())
