import typer

app = typer.Typer(help="RepCheck CLI")


@app.command()
def analyze(image: str, brand: str = "", model: str = ""):
    """Dry-run analysis entrypoint (MVP placeholder)."""
    typer.echo("RepCheck analyze is not wired yet. Use as a placeholder for now.")
    typer.echo(f"image={image} brand={brand} model={model}")


if __name__ == "__main__":
    app()
