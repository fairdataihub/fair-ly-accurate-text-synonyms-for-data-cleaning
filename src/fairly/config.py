"""Per-field normalization configuration."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .embeddings import DEFAULT_MODEL


@dataclass
class FieldConfig:
    """How to normalize one metadata field.

    strategy   "semantic" (embed + HDBSCAN synonym-lustre), "geocode" (place lookup +
               group by City, Country), or "controlled" (fold to a fixed vocabulary of
               canonical ids -- for license/rights, country codes, resource types).
    eps        HDBSCAN ``cluster_selection_epsilon`` (semantic only). Larger =
               more aggressive merging. Tune with :mod:`fairly.validate`.
    holdout    hold acronyms / short tokens out of clustering (semantic only).
    authority  ``None`` or ``"ror"`` -- split clusters spanning >=2 RORs.
    identity_guard  never map a variant to a canonical that drops or adds an
               identifying word (:mod:`fairly.identity`). On for organization fields.
    cleaner    a :class:`fairly.cleaners.Cleaner` run before clustering; values it
               drops are replaced with ``fallback`` (or removed if ``fallback`` is None).
    """

    name: str
    strategy: str = "semantic"
    eps: float = 0.15
    holdout: bool = True
    authority: Optional[str] = None
    identity_guard: bool = False
    min_cluster_size: int = 2
    min_samples: int = 1
    cluster_method: str = "leaf"
    threshold: float = 0.5  # cooccur: term-term TF-IDF co-occurrence cosine above which two terms link
    top_k: int = 0          # cooccur: keep only each node's top_k neighbours (0=unbounded); set for large vocab
    lexicon: object = None  # cooccur: a list of synonym groups, or a path to a pickle of one (UMLS-style)
    embedding_model: str = DEFAULT_MODEL
    cleaner: object = None  # fairly.cleaners.Cleaner | None
    fallback: Optional[str] = None
    vocab: object = None  # fairly.controlled.ControlledVocabulary | None (strategy="controlled")
    description: str = ""

    def __post_init__(self):
        if self.strategy not in ("semantic", "geocode", "controlled", or "cooccur" (requires the graph extra; supply docs and/or a lexicon), "cooccur"):
            raise ValueError(f"unknown strategy {self.strategy!r}")
        if self.authority not in (None, "ror"):
            raise ValueError(f"unknown authority {self.authority!r}")
        if self.strategy == "controlled" and self.vocab is None:
            raise ValueError("strategy 'controlled' requires a `vocab` (ControlledVocabulary)")
