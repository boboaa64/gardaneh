"""Command-line interface.

Every subcommand operates on exactly one instance and never touches another
instance's files. ``init`` prints the initial access token once; nothing else
ever prints a token value.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from .errors import ConfigError, GatewayError
from .instances import (
    create_instance,
    list_instances,
    load_tokens,
    read_session,
    resolve_instance,
    validate_instance_name,
)
from .logging_setup import configure_logging
from .mcp import serve_stdio
from .paths import PRIVATE_FILE_MODE, default_data_root, instances_root
from .providers.base import Provider
from .providers.registry import create_provider, known_provider_types
from .secrets import active_records, new_token_record, save_token_store
from .server import build_server, run_instance
from .service import GatewayService

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse arguments and dispatch to one subcommand."""
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return EXIT_USAGE
    try:
        return int(handler(args))
    except GatewayError as exc:
        print("error: {} [{}]".format(exc.message, exc.code), file=sys.stderr)
        return EXIT_FAILURE
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gardaneh",
        description="Local, multi-instance gateway between chat providers and MCP/OpenAI clients.",
    )
    parser.add_argument("--data-root", metavar="DIR", default=None,
                        help="override the data root (default: $GARDANEH_HOME or ~/.local/share/gardaneh)")
    parser.add_argument("--version", action="version", version="gardaneh {}".format(__version__))
    subparsers = parser.add_subparsers(dest="command")

    init = subparsers.add_parser("init", help="create a new, isolated instance")
    init.add_argument("name", help="instance name (1-32 chars of [a-z0-9._-])")
    init.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    init.add_argument("--port", type=int, default=None, help="fixed port; otherwise a free one is picked")
    init.add_argument("--provider", default="mock", help="provider type (default: mock)")
    init.add_argument("--option", action="append", default=[], metavar="KEY=VALUE",
                      help="provider option; repeatable")
    init.add_argument("--options-json", default=None, metavar="JSON",
                      help="provider options as one JSON object (use this for a chain)")
    init.add_argument("--options-file", default=None, metavar="FILE",
                      help="read provider options from a JSON file instead of the command line")
    init.add_argument("--allow-remote", action="store_true",
                      help="acknowledge binding to a non-loopback address")
    init.add_argument("--token-label", default="default", help="label for the first token")
    init.add_argument("--force", action="store_true", help="replace an existing instance directory")
    init.set_defaults(handler=cmd_init)

    list_cmd = subparsers.add_parser("list", help="list every instance in the data root")
    list_cmd.add_argument("--json", action="store_true", help="emit JSON instead of a table")
    list_cmd.set_defaults(handler=cmd_list)

    show = subparsers.add_parser("show", help="print the configuration of one instance")
    show.add_argument("name")
    show.set_defaults(handler=cmd_show)

    services = subparsers.add_parser("services", help="show the chain members and their health")
    services.add_argument("name")
    services.set_defaults(handler=cmd_services)

    status = subparsers.add_parser("status", help="print the routing snapshot of one instance")
    status.add_argument("name")
    status.set_defaults(handler=cmd_status)

    run = subparsers.add_parser("run", help="serve one instance in the foreground")
    run.add_argument("name")
    run.add_argument("--host", default=None, help="override the configured bind address")
    run.add_argument("--port", type=int, default=None, help="override the configured port")
    run.set_defaults(handler=cmd_run)

    mcp = subparsers.add_parser("mcp", help="serve one instance over stdio (MCP transport)")
    mcp.add_argument("name")
    mcp.set_defaults(handler=cmd_mcp)

    token = subparsers.add_parser("token", help="manage access tokens of one instance")
    token_sub = token.add_subparsers(dest="token_command")
    token_add = token_sub.add_parser("add", help="mint a new token and print it once")
    token_add.add_argument("name")
    token_add.add_argument("--label", default="client")
    token_add.set_defaults(handler=cmd_token_add)
    token_list = token_sub.add_parser("list", help="list token fingerprints")
    token_list.add_argument("name")
    token_list.set_defaults(handler=cmd_token_list)
    token_revoke = token_sub.add_parser("revoke", help="revoke a token by id")
    token_revoke.add_argument("name")
    token_revoke.add_argument("--id", required=True, dest="token_id")
    token_revoke.set_defaults(handler=cmd_token_revoke)

    doctor = subparsers.add_parser("doctor", help="verify layout, permissions, ports and providers")
    doctor.add_argument("name", nargs="?", default=None)
    doctor.set_defaults(handler=cmd_doctor)

    providers = subparsers.add_parser("providers", help="list the available provider types")
    providers.set_defaults(handler=cmd_providers)

    return parser


# -- commands ----------------------------------------------------------
def cmd_init(args: argparse.Namespace) -> int:
    root = _root(args)
    options = _parse_options(args.option, args.options_json, args.options_file)
    instance, raw_token = create_instance(
        root,
        args.name,
        host=args.host,
        port=args.port,
        provider=args.provider,
        provider_options=options,
        allow_remote=args.allow_remote,
        token_label=args.token_label,
        overwrite=args.force,
    )
    print("instance     : {}".format(instance.name))
    print("directory    : {}".format(instance.directory))
    print("address      : {}".format(instance.config.address))
    print("provider     : {}".format(instance.config.provider.type))
    print("config file  : {}".format(instance.config_file))
    print("session file : {} (mode 0600)".format(instance.session_file))
    print("tokens file  : {} (mode 0600)".format(instance.tokens_file))
    print()
    print("access token (shown once, store it now):")
    print("  {}".format(raw_token))
    print()
    print("start it with: gardaneh run {}".format(instance.name))
    return EXIT_OK


def cmd_list(args: argparse.Namespace) -> int:
    root = _root(args)
    listings = list_instances(root)
    if args.json:
        print(json.dumps([listing.as_dict() for listing in listings], indent=2, ensure_ascii=False))
        return EXIT_OK
    if not listings:
        print("no instances under {}".format(instances_root(root)))
        return EXIT_OK
    print("{:<18} {:<6} {:<18} {:<6} {}".format("INSTANCE", "PORT", "PROVIDER", "AUTH", "STATUS"))
    for listing in listings:
        print("{:<18} {:<6} {:<18} {:<6} {}".format(
            listing.name,
            listing.port if listing.port is not None else "-",
            listing.provider or "-",
            "on" if listing.auth_enabled else "off",
            "ok" if listing.valid else "invalid",
        ))
        if listing.error:
            print("  ! {}".format(listing.error))
    return EXIT_OK


def cmd_show(args: argparse.Namespace) -> int:
    instance = resolve_instance(_root(args), args.name)
    print(json.dumps(instance.config.to_dict(), indent=2, ensure_ascii=False))
    return EXIT_OK


def cmd_services(args: argparse.Namespace) -> int:
    instance = resolve_instance(_root(args), args.name)
    provider = _provider_for(instance)
    snapshot = provider.status() if hasattr(provider, "status") else {}
    if not snapshot:
        print("instance {} uses provider '{}', which is a single service".format(
            instance.name, provider.provider_type))
        return EXIT_OK
    print("instance       : {}".format(instance.name))
    print("active service : {}".format(snapshot.get("active_service")))
    print("strategy       : {}".format(snapshot.get("strategy", provider.provider_type)))
    print("updated at     : {}".format(snapshot.get("updated_at", "-")))
    print()
    print("{:<16} {:<18} {:<9} {:<9} {}".format("SERVICE", "TYPE", "HEALTH", "FAILURES", "LAST ERROR"))
    for info in snapshot.get("services", []):
        print("{:<16} {:<18} {:<9} {:<9} {}".format(
            info["name"],
            info["type"],
            "healthy" if info["healthy"] else "cooldown",
            info["failures"],
            info["last_error"] or "-",
        ))
    print()
    print("Live state comes from this instance's own state file; a running server keeps it current.")
    return EXIT_OK


def cmd_status(args: argparse.Namespace) -> int:
    instance = resolve_instance(_root(args), args.name)
    provider = _provider_for(instance)
    snapshot = provider.status() if hasattr(provider, "status") else {
        "provider": provider.provider_type,
        "active_service": provider.provider_type,
    }
    snapshot = dict(snapshot)
    snapshot.update({
        "host": instance.config.server.host,
        "port": instance.config.server.port,
        "auth_enabled": instance.config.auth.enabled,
    })
    print(json.dumps(snapshot, indent=2, ensure_ascii=False))
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    instance = resolve_instance(_root(args), args.name)
    logger = configure_logging(instance.config.logging.level, instance.log_file)
    if args.host is None and args.port is None:
        return run_instance(instance, logger=logger)
    service = GatewayService(instance, logger)
    server = build_server(service, host=args.host, port=args.port, logger=logger)
    return _serve_foreground(instance, service, server, logger)


def cmd_mcp(args: argparse.Namespace) -> int:
    instance = resolve_instance(_root(args), args.name)
    logger = configure_logging("WARNING", None)
    service = GatewayService(instance, logger)
    try:
        return serve_stdio(service)
    finally:
        service.close()


def cmd_token_add(args: argparse.Namespace) -> int:
    instance = resolve_instance(_root(args), args.name)
    store = load_tokens(instance)
    raw, record = new_token_record(args.label)
    tokens = list(store.get("tokens", []))
    tokens.append(record)
    save_token_store(instance.tokens_file, {"version": 1, "tokens": tokens})
    print("token id     : {}".format(record["id"]))
    print("label        : {}".format(record["label"]))
    print("token        : {}".format(raw))
    print("tokens file  : {} (mode 0600)".format(instance.tokens_file))
    return EXIT_OK


def cmd_token_list(args: argparse.Namespace) -> int:
    instance = resolve_instance(_root(args), args.name)
    records = load_tokens(instance).get("tokens", [])
    if not records:
        print("no tokens for instance {}".format(instance.name))
        return EXIT_OK
    print("{:<18} {:<14} {:<14} {}".format("ID", "FINGERPRINT", "LABEL", "STATUS"))
    for record in records:
        print("{:<18} {:<14} {:<14} {}".format(
            str(record.get("id", "-")),
            str(record.get("fingerprint", "-")),
            str(record.get("label", "-")),
            "revoked" if record.get("revoked") else "active",
        ))
    return EXIT_OK


def cmd_token_revoke(args: argparse.Namespace) -> int:
    instance = resolve_instance(_root(args), args.name)
    store = load_tokens(instance)
    found = False
    tokens: List[Dict[str, Any]] = []
    for record in store.get("tokens", []):
        item = dict(record)
        if str(item.get("id")) == args.token_id:
            item["revoked"] = True
            found = True
        tokens.append(item)
    if not found:
        raise ConfigError("no token with id {!r} in instance {!r}".format(args.token_id, instance.name))
    save_token_store(instance.tokens_file, {"version": 1, "tokens": tokens})
    print("revoked token {} in instance {}".format(args.token_id, instance.name))
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    root = _root(args)
    problems: List[str] = []
    targets = []
    if args.name:
        targets.append(resolve_instance(root, args.name))
    else:
        listings = list_instances(root)
        if not listings:
            print("no instances under {}".format(instances_root(root)))
            return EXIT_OK
        for listing in listings:
            if not listing.valid:
                problems.append("{}: {}".format(listing.name, listing.error))
                continue
            try:
                targets.append(resolve_instance(root, listing.name))
            except GatewayError as exc:
                problems.append("{}: {}".format(listing.name, exc.message))

    for instance in targets:
        problems.extend(_check_instance(instance))

    if problems:
        print("problems found:")
        for problem in problems:
            print("  - {}".format(problem))
        return EXIT_FAILURE
    print("all checks passed for {} instance(s)".format(len(targets)))
    return EXIT_OK


def cmd_providers(args: argparse.Namespace) -> int:
    for provider_type in known_provider_types():
        print(provider_type)
    return EXIT_OK


# -- helpers -----------------------------------------------------------
def _root(args: argparse.Namespace) -> Path:
    value = getattr(args, "data_root", None)
    return Path(value).expanduser() if value else default_data_root()


def _parse_options(
    pairs: Sequence[str], json_text: Optional[str], options_file: Optional[str] = None
) -> Dict[str, Any]:
    options: Dict[str, Any] = {}
    if options_file:
        path = Path(options_file).expanduser()
        if not path.is_file():
            raise ConfigError("--options-file {} does not exist".format(options_file))
        try:
            from_file = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError("--options-file {} is not valid JSON: {}".format(options_file, exc))
        if not isinstance(from_file, dict):
            raise ConfigError("--options-file must contain a JSON object")
        options.update(from_file)
    if json_text:
        try:
            parsed = json.loads(json_text)
        except json.JSONDecodeError as exc:
            raise ConfigError("--options-json is not valid JSON: {}".format(exc.msg))
        if not isinstance(parsed, dict):
            raise ConfigError("--options-json must be a JSON object")
        options.update(parsed)
    for pair in pairs:
        key, separator, value = pair.partition("=")
        if not separator or not key.strip():
            raise ConfigError("--option must be given as KEY=VALUE, got {!r}".format(pair))
        options[key.strip()] = _coerce(value.strip())
    return options


def _coerce(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _provider_for(instance) -> Provider:
    return create_provider(
        instance.config.provider.type,
        instance.config.provider.options,
        read_session(instance),
        {"state_dir": str(instance.state_dir), "instance": instance.name},
    )


def _check_instance(instance) -> List[str]:
    problems: List[str] = []
    for path in (instance.session_file, instance.tokens_file):
        if not path.exists():
            problems.append("{}: {} is missing".format(instance.name, path.name))
            continue
        mode = path.stat().st_mode & 0o777
        if mode != PRIVATE_FILE_MODE:
            problems.append("{}: {} has mode {:03o}, expected {:03o}".format(
                instance.name, path.name, mode, PRIVATE_FILE_MODE))
    try:
        provider = _provider_for(instance)
    except GatewayError as exc:
        problems.append("{}: provider {} is unusable: {}".format(
            instance.name, instance.config.provider.type, exc.message))
    else:
        if provider.provider_type == "chain":
            states = provider.services()  # type: ignore[attr-defined]
            if states and all(not state.is_healthy() for state in states):
                problems.append(
                    "{}: every chain service is cooling down; requests will fail until one recovers"
                    .format(instance.name)
                )
        provider.close()
    if instance.config.auth.enabled and not active_records(load_tokens(instance)):
        problems.append(
            "{}: authentication is enabled but no active token exists".format(instance.name)
        )
    return problems


def _serve_foreground(instance, service: GatewayService, server, logger) -> int:
    from .server import _install_signal_handlers, _remove_pid_file, _write_pid_file

    service.start_background()
    _install_signal_handlers()
    _write_pid_file(instance)
    logger.info("serving instance=%s address=%s", instance.name, server.server_address[:2])
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        logger.info("shutdown requested")
    finally:
        server.server_close()
        service.close()
        _remove_pid_file(instance)
    return EXIT_OK


def validate_name(value: str) -> str:
    """Expose the instance-name rule to scripts."""
    return validate_instance_name(value)
