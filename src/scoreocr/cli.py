import argparse
import os
import sys
from functools import partial
from pathlib import Path

from scoreocr.pipeline import run_pipeline
from scoreocr.workspace import Workspace

PROVIDERS = ("openrouter", "anthropic")
DEFAULT_PROVIDER = "openrouter"
EFFORTS = ("low", "medium", "high", "xhigh", "max")


def _default_anthropic_model() -> str:
    from scoreocr.claude.interpreter import MODEL

    return MODEL


def _tiers(client, model: str, fast_model: str | None, effort: str | None):
    """Pair a first-pass interpreter with the escalation tier behind it.

    The interpret stage reads whole systems on the returned instance and hands
    only the measures that fail validation to `escalation`. Both tiers share one
    client — the model travels per request — so the pairing costs nothing but a
    second object. With no `--fast-model` the two differ only in effort, which is
    still the dial that matters most: output tokens dominate the bill.
    """
    from scoreocr.claude.interpreter import DEFAULT_EFFORT, ESCALATION_EFFORT, Interpreter

    strong = Interpreter(client, model=model, effort=ESCALATION_EFFORT)
    return Interpreter(client, model=fast_model or model,
                       effort=effort or DEFAULT_EFFORT, escalation=strong)


def _reject_openrouter_id(model: str, flag: str) -> None:
    # "vendor/model" is OpenRouter's namespace; the Anthropic API would just
    # 404 on it. Fail here naming both, rather than silently rewriting a
    # model the user asked for by name.
    raise RuntimeError(
        f"{flag} {model!r} looks like an OpenRouter id, but the anthropic "
        f"provider was selected. Use a bare Anthropic model id (e.g. "
        f"{_default_anthropic_model()}), or switch to --provider openrouter."
    )


def _build_anthropic(model: str | None, fast_model: str | None = None,
                     effort: str | None = None):
    import anthropic

    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add "
            "your key, or export ANTHROPIC_API_KEY in your shell."
        )
    if model and "/" in model:
        _reject_openrouter_id(model, "model")
    if fast_model and "/" in fast_model:
        _reject_openrouter_id(fast_model, "fast model")
    return _tiers(anthropic.Anthropic(), model or _default_anthropic_model(),
                  fast_model, effort)


def _build_openrouter(model: str | None, fast_model: str | None = None,
                      effort: str | None = None):
    from scoreocr.openrouter import DEFAULT_MODEL, OpenRouterClient

    model = model or DEFAULT_MODEL
    return _tiers(OpenRouterClient(model=model), model, fast_model, effort)


def _declared_provider(provider: str | None) -> tuple[str, bool]:
    """(provider, was_explicit) before any missing-key fallback is applied."""
    requested = provider or os.environ.get("SCOREOCR_PROVIDER")
    return (requested or DEFAULT_PROVIDER).lower(), requested is not None


def resolve_provider(provider: str | None = None) -> str:
    """Which provider build_interpreter would use, without building anything.

    The web app needs this to decide whether an OpenRouter-namespaced model
    dropdown means anything, and it answers on a page load -- so unlike
    build_interpreter it must not need an API key or construct a client.
    """
    from dotenv import load_dotenv

    load_dotenv()
    declared, explicit = _declared_provider(provider)
    if declared not in PROVIDERS:
        raise RuntimeError(
            f"unknown provider {declared!r}; expected one of {', '.join(PROVIDERS)}."
        )
    # Only fall back when openrouter was the default rather than a choice -- an
    # explicit --provider openrouter should fail loudly instead.
    if (declared == "openrouter" and not explicit
            and not os.environ.get("OPENROUTER_API_KEY")
            and os.environ.get("ANTHROPIC_API_KEY")):
        return "anthropic"
    return declared


def build_interpreter(provider: str | None = None, model: str | None = None,
                      fast_model: str | None = None, effort: str | None = None):
    """Construct an Interpreter for the selected provider.

    OpenRouter is the default because it fronts every model worth pointing at
    this pipeline. `--provider` / `--model` / `--fast-model` / `--effort` win
    over `SCOREOCR_PROVIDER` / `SCOREOCR_MODEL` / `SCOREOCR_FAST_MODEL` /
    `SCOREOCR_EFFORT`, which win over these defaults.

    The returned Interpreter is the first-pass tier; the escalation tier hangs
    off it as `.escalation` (see `_tiers`).
    """
    from dotenv import load_dotenv

    # Load API keys from a .env file in the project root if present. Real shell
    # environment variables take precedence — load_dotenv does not override
    # what is already set.
    load_dotenv()

    declared, _ = _declared_provider(provider)
    resolved = resolve_provider(provider)
    model = model or os.environ.get("SCOREOCR_MODEL") or None
    fast_model = fast_model or os.environ.get("SCOREOCR_FAST_MODEL") or None
    effort = effort or os.environ.get("SCOREOCR_EFFORT") or None
    # resolve_provider already validated the provider and raised on an unknown
    # one, so there is no second check here.
    if effort is not None and effort not in EFFORTS:
        raise RuntimeError(
            f"unknown effort {effort!r}; expected one of {', '.join(EFFORTS)}."
        )

    if declared == "openrouter" and resolved == "anthropic":
        # An OpenRouter-namespaced model id ("vendor/model") is meaningless
        # to the Anthropic API, so drop it rather than pass it through.
        carried = model if model and "/" not in model else None
        carried_fast = fast_model if fast_model and "/" not in fast_model else None
        print(
            "warning: OPENROUTER_API_KEY is not set; falling back to the "
            f"anthropic provider (model {carried or _default_anthropic_model()}). "
            "Set OPENROUTER_API_KEY, or pass --provider anthropic to silence this.",
            file=sys.stderr,
        )
        return _build_anthropic(carried, carried_fast, effort)

    if resolved == "openrouter" and not os.environ.get("OPENROUTER_API_KEY"):
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set. Copy .env.example to .env and add "
            "your key, export OPENROUTER_API_KEY in your shell, or pass "
            "--provider anthropic to use the Anthropic API directly."
        )

    if resolved == "openrouter":
        return _build_openrouter(model, fast_model, effort)
    return _build_anthropic(model, fast_model, effort)


def _add_provider_args(parser: argparse.ArgumentParser) -> None:
    from scoreocr.claude.interpreter import DEFAULT_EFFORT

    parser.add_argument(
        "--provider", choices=PROVIDERS, default=None,
        help=f"inference provider (default: {DEFAULT_PROVIDER}, or $SCOREOCR_PROVIDER)",
    )
    parser.add_argument(
        "--model", default=None,
        help="model id used to re-read measures the first pass could not read "
             "cleanly (default: $SCOREOCR_MODEL, else the provider default)",
    )
    parser.add_argument(
        "--fast-model", default=None,
        help="cheaper model id for the first pass over each system; measures that "
             "fail validation are re-read on --model (default: $SCOREOCR_FAST_MODEL, "
             "else --model)",
    )
    parser.add_argument(
        "--effort", choices=EFFORTS, default=None,
        help=f"reasoning effort for the first pass (default: {DEFAULT_EFFORT}, or "
             f"$SCOREOCR_EFFORT); re-reads always run at high effort",
    )


def _run(args) -> int:
    ws = Workspace.create(args.jobs_root)
    print(f"job: {ws.root}")
    try:
        interpreter = build_interpreter(
            args.provider, args.model, args.fast_model, args.effort)
    except Exception as exc:
        state = ws.load_state()
        state.status = "failed:startup"
        state.error = str(exc)
        ws.save_state(state)
        print(f"error: failed:startup: {exc}", file=sys.stderr)
        return 1
    result = run_pipeline(
        ws, interpreter, args.pages,
        self_check=args.self_check, max_workers=args.max_workers,
    )
    if result.status.startswith("failed:"):
        print(f"error: {result.status}: {result.error}", file=sys.stderr)
        return 1
    for issue in result.issues:
        print(f"VALIDATION [{issue.code}] measure {issue.measure}: {issue.message}",
              file=sys.stderr)
    print(f"score:    {ws.output_dir / 'score.musicxml'}")
    for entry in ws.load_state().pages:
        print(f"page {entry.page}: {ws.page_output_dir(entry.page) / 'page.musicxml'}")
    print(f"previews: {ws.output_dir / 'preview'}")
    return 1 if result.issues else 0


def _serve(args) -> int:
    import uvicorn

    if args.reload:
        # A reloading server re-imports the app in a child process, so uvicorn
        # needs an import string and the config has to travel as environment.
        # --provider/--model are exported rather than passed so that
        # build_interpreter's own lookup finds them; load_dotenv never overrides
        # a real env var, so the flags still beat .env as they do without
        # --reload.
        os.environ["SCOREOCR_JOBS_ROOT"] = str(args.jobs_root)
        if args.provider:
            os.environ["SCOREOCR_PROVIDER"] = args.provider
        if args.model:
            os.environ["SCOREOCR_MODEL"] = args.model
        if args.fast_model:
            os.environ["SCOREOCR_FAST_MODEL"] = args.fast_model
        if args.effort:
            os.environ["SCOREOCR_EFFORT"] = args.effort
        uvicorn.run(
            "scoreocr.web.app:app_from_env", factory=True,
            host=args.host, port=args.port, reload=True,
            # Watch the package, not uvicorn's default of the whole cwd — which
            # here contains data/jobs, i.e. every file a running job writes.
            reload_dirs=[str(Path(__file__).resolve().parent)],
        )
        return 0

    from scoreocr.web.app import create_app

    if args.model:
        os.environ["SCOREOCR_MODEL"] = args.model

    app = create_app(
        args.jobs_root,
        # The partial pins the provider and the two escalation dials; only the
        # model arrives per batch, positionally, and build_interpreter falls back
        # to SCOREOCR_MODEL when it is None. Keeping --fast-model / --effort
        # pinned here is what stops a dropdown choice from silently discarding
        # the operator's cost strategy: the batch's model becomes the escalation
        # tier, and the first pass still uses --fast-model when one is set.
        build_interpreter=partial(build_interpreter, args.provider,
                                  fast_model=args.fast_model, effort=args.effort),
        # /api/models needs the flag too: without --reload it never reaches the
        # environment, so resolve_provider could not otherwise see it.
        provider=args.provider,
    )
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="score-transcribe")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="transcribe pages into MusicXML")
    run.add_argument("pages", nargs="+", type=Path)
    run.add_argument("--jobs-root", type=Path, default=Path("data/jobs"))
    run.add_argument("--self-check", action="store_true")
    run.add_argument("--max-workers", type=int, default=4)
    _add_provider_args(run)

    serve = sub.add_parser("serve", help="run the web app")
    serve.add_argument("--jobs-root", type=Path, default=Path("data/jobs"))
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--reload", action="store_true",
        help="restart when the Python source changes (development)",
    )
    _add_provider_args(serve)

    args = parser.parse_args(argv)
    if args.command == "run":
        return _run(args)
    if args.command == "serve":
        return _serve(args)
    parser.error(f"unknown command {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
