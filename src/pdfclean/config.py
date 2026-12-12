"""
PDFClean Pro - Configuration.

Centralised application configuration.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class AppConfig:
    """
    Global application configuration.
    """

    application_name: str = "PDFClean Pro"
    version: str = "0.1.0"

    log_level: str = "INFO"

    output_suffix: str = "_clean"

    keep_backup: bool = False

    overwrite_output: bool = False

    debug: bool = False

    # Commande space : les espaces d'une même page du PDF d'origine sont
    # conservés jusqu'à ce nombre de lignes vides ; un espace plus grand est
    # réduit à ce nombre de lignes.
    space_max_blank_lines: float = 4.0

    # Commande space : nombre minimal de lignes vides sous chaque cadre,
    # ou sous la ligne de texte qui dépasse du cadre. 0 : aucun minimum.
    space_lines_after_frame: float = 1.0

    # Commande space : nombre minimal de lignes vides au-dessus de chaque
    # titre, sauf en haut de page. 0 : aucun minimum.
    space_lines_before_title: float = 1.0

    @property
    def output_extension(self) -> str:
        """
        Output PDF extension.
        """
        return ".pdf"

    def build_output_filename(self, input_file: Path) -> Path:
        """
        Build the output filename from an input PDF.

        Example
        -------
        cours.pdf
            ->
        cours_clean.pdf
        """

        return input_file.with_name(
            f"{input_file.stem}{self.output_suffix}{self.output_extension}"
        )


CONFIG = AppConfig()