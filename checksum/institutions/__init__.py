"""One module per institution/statement format, each exporting CONFIG.
Real configs reference real layouts: keep them out of any public repo if the
patterns reveal anything sensitive (they shouldn't contain account numbers)."""
from . import acme_checking, example_card

ALL_CONFIGS = [acme_checking.CONFIG, example_card.CONFIG]
