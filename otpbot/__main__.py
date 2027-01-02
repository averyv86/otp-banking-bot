"""Entry point: `python -m otpbot` (poll forever) or `--once` (single pass)."""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
from dataclasses import replace
from pathlib import Path

from . import __version__
from .app import OTPBot
from .config import Config, apply_saved_settings, load_config
from .events import Events
from .mailbox import MaildirSource, make_source
from .store import Store
from .telegram import ConsoleTransport, make_transport
from .voice import VoiceService
from .web import WebApp

DEMO_ROOT = Path("/tmp/opencode/otp-bot-demo")


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def run_demo() -> int:
    """End-to-end offline demo: sample bank emails -> parsed codes -> messages."""
    samples = Path(__file__).resolve().parent / "samples"
    if not samples.is_dir():
        print(f"samples directory missing: {samples}", file=sys.stderr)
        return 1

    shutil.rmtree(DEMO_ROOT, ignore_errors=True)
    maildir = DEMO_ROOT / "maildir"
    for sub in ("new", "cur", "tmp"):
        (maildir / sub).mkdir(parents=True)

    files = sorted(samples.glob("*.eml"))
    for index, path in enumerate(files, start=1):
        # Distinct mtimes make the Maildir ordering deterministic.
        target = maildir / "new" / path.name
        shutil.copyfile(path, target)
        import os
        stamp = 1_700_000_000 + index
        os.utime(target, (stamp, stamp))

    cfg = Config(
        maildir_dir=maildir,
        db_path=DEMO_ROOT / "demo.sqlite3",
        telegram_chat_id=1,
        poll_interval=15,
    )
    setup_logging("INFO")
    store = Store(cfg.db_path)
    bot = OTPBot(cfg, store, MaildirSource(maildir), ConsoleTransport())

    print(f"Demo mailbox: {len(files)} sample emails")
    first, stats = bot.process_once()
    second, _ = bot.process_once()
    print(f"Pass 1: {first} code(s) relayed, {stats['scanned']} emails scanned")
    print(f"Pass 2: {second} code(s) relayed (dedupe by Message-ID)")
    print(f"Stored codes: {stats['codes']} · DB: {cfg.db_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="otpbot", description="Bank OTP -> Telegram relay")
    parser.add_argument("--once", action="store_true", help="poll the mailbox once and exit")
    parser.add_argument("--demo", action="store_true", help="offline demo with sample emails")
    parser.add_argument("--web", action="store_true", help="run the web dashboard / PWA")
    parser.add_argument("--host", help="web bind address (default from WEB_HOST)")
    parser.add_argument("--port", type=int, help="web port (default from WEB_PORT)")
    parser.add_argument("--version", action="version", version=f"otpbot {__version__}")
    args = parser.parse_args(argv)

    if args.demo:
        return run_demo()
    if args.web and args.once:
        parser.error("--web and --once cannot be combined")

    cfg = load_config()
    if args.host or args.port:
        cfg = replace(
            cfg,
            web_host=args.host or cfg.web_host,
            web_port=args.port if args.port is not None else cfg.web_port,
        )
    setup_logging(cfg.log_level)

    if args.web:
        if not cfg.web_password:
            raise SystemExit("WEB_PASSWORD must be set to use --web")
        store = Store(cfg.db_path)
        apply_saved_settings(cfg, store)
        bot = OTPBot(cfg, store, make_source(cfg), make_transport(cfg), events=Events())
        voice = VoiceService(cfg, store, bot.voice_notify)
        bot.voice = voice
        web = WebApp(cfg, store, bot, bot.events, voice=voice)
        try:
            server = web.make_server()
        except OSError as exc:
            raise SystemExit(f"cannot bind {cfg.web_host}:{cfg.web_port}: {exc}") from None
        log = logging.getLogger("otpbot.web")
        log.info("web UI on %s (bind %s:%s)", web.url, cfg.web_host, cfg.web_port)
        log.info("mail source: %s", cfg.source_label)
        bot.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            log.info("stopping")
        finally:
            bot.stop()
            server.server_close()
        return 0

    store = Store(cfg.db_path)
    apply_saved_settings(cfg, store)
    source = make_source(cfg)
    transport = make_transport(cfg)
    bot = OTPBot(cfg, store, source, transport)
    bot.voice = VoiceService(cfg, store, bot.voice_notify)

    if args.once:
        try:
            forwarded = bot.check_mail()
        except Exception as exc:
            print(f"check failed: {exc}", file=sys.stderr)
            return 1
        stats = store.stats()
        print(
            f"{forwarded} new code(s) relayed; "
            f"{stats['scanned']} emails scanned, {stats['codes']} codes stored"
        )
        return 0

    bot.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
