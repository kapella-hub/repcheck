"""RepCheck CLI.

Commands:
- repcheck test <image_path> : run a one-off analysis against OpenAI Vision
- repcheck bot twitter       : run the Twitter/X mentions bot (polling)

Config is via environment variables; see docs/API_KEYS.md.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import typer
from dotenv import load_dotenv
from rich import print as rprint

from repcheck.analysis import AnalysisEngine
from repcheck.bots.twitter_bot import TwitterBot, TwitterBotConfig
from repcheck.services.vision import OpenAIVisionService

app = typer.Typer(help="RepCheck CLI")


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@app.callback()
def main(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging"),
    env_file: Path | None = typer.Option(
        None, "--env-file", help="Optional .env file to load (in addition to current environment)"
    ),
):
    """RepCheck command line."""

    _setup_logging(verbose)
    load_dotenv()  # load default .env if present
    if env_file:
        load_dotenv(env_file)


@app.command("test")
def test_cmd(
    image_path: Path = typer.Argument(..., exists=True, dir_okay=False, help="Path to an image"),
    brand: str = typer.Option("", help="Optional declared brand"),
    model: str = typer.Option("", help="Optional declared model"),
    json_out: bool = typer.Option(False, "--json", help="Print raw structured output as JSON"),
):
    """Run a single-image analysis (useful for prompt tuning / debugging)."""

    vision = OpenAIVisionService()
    engine = AnalysisEngine(vision)
    result = engine.analyze_image(
        image_path=str(image_path),
        declared_brand=brand or None,
        declared_model=model or None,
    )

    if json_out:
        payload = {
            "verdict": result.verdict,
            "authenticity_confidence": result.authenticity_confidence,
            "assessment_confidence": result.assessment_confidence,
            "suspected_brand": result.suspected_brand,
            "suspected_model": result.suspected_model,
            "suspected_reference": result.suspected_reference,
            "missing_views": result.missing_views,
            "reply_text": result.reply_text,
            "vision": result.vision.model_dump(),
        }
        rprint(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        rprint(result.reply_text)


bot_app = typer.Typer(help="Run bots")
app.add_typer(bot_app, name="bot")


@bot_app.command("twitter")
def bot_twitter(
    poll_interval: float = typer.Option(20.0, help="Polling interval (seconds)"),
    state_path: Path = typer.Option(
        Path(".repcheck-twitter-state.json"), help="Path to store since_id state"
    ),
):
    """Run the Twitter/X mentions bot."""

    cfg = TwitterBotConfig(poll_interval_s=poll_interval, state_path=str(state_path))
    bot = TwitterBot.from_env(config=cfg)
    bot.run_forever()


config_app = typer.Typer(help="Config helpers")
app.add_typer(config_app, name="config")


@config_app.command("doctor")
def config_doctor():
    """Show which environment variables are missing."""

    required_openai = ["OPENAI_API_KEY"]
    required_x = ["X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET"]

    def missing(keys: list[str]) -> list[str]:
        return [k for k in keys if not os.getenv(k)]

    mo = missing(required_openai)
    mx = missing(required_x)

    if not mo and not mx:
        rprint("All required env vars look set.")
        raise typer.Exit(code=0)

    if mo:
        rprint("Missing OpenAI vars:")
        for k in mo:
            rprint(f"- {k}")

    if mx:
        rprint("Missing X/Twitter vars:")
        for k in mx:
            rprint(f"- {k}")

    raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
