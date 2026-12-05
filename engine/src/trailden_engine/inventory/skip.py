"""A file the inventory could not look into. It carries a fixed code and nothing from the file."""

from __future__ import annotations


class ScanSkip(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
