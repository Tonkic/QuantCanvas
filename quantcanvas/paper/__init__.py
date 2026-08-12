from functools import lru_cache

from .ledger import PaperLedger


@lru_cache
def get_paper_ledger() -> PaperLedger:
    return PaperLedger()

__all__ = ["PaperLedger", "get_paper_ledger"]
