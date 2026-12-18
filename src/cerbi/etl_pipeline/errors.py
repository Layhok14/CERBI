"""Exceptions raised by batch ETL stages. The runner is the only place that catches them."""

from __future__ import annotations


class EtlError(Exception):
    """Base class for every batch ETL failure."""


class ExtractionError(EtlError):
    """The source could not be read completely."""


class UnknownDimensionError(EtlError):
    """Source names do not map to any known dimension key."""


class LoadError(EtlError):
    """A batch could not be written to ClickHouse."""
