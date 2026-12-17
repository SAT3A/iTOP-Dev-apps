"""Batching for compiler V2: by unit count and an input-token estimate, not by section.

A batch has TARGET units (the model must answer for each of them) and CONTEXT units (read only: headings, list intro, table
header, parent items, the neighbours of the batch). Context is never cut to fit a budget: it carries scope and exceptions.
A target that alone exceeds the budget gets a batch of its own. Defaults are starting points to tune, not SLAs.
"""
from dataclasses import dataclass, field, replace

CHARS_PER_TOKEN = 3            # conservative for Indonesian/English mixed text (real value is nearer 3.5-4)
UNIT_OVERHEAD_TOKENS = 14      # ids, kind and JSON punctuation around each unit


def estimate_tokens(text):
    return len(text) // CHARS_PER_TOKEN + 1


def unit_tokens(unit):
    return estimate_tokens(unit.text) + UNIT_OVERHEAD_TOKENS


@dataclass(frozen=True)
class Batch:
    stage: str
    index: int
    targets: tuple             # Unit
    context: tuple             # Unit, never also a target
    estimated_tokens: int = 0
    oversize: bool = False     # one target alone is larger than the input budget
    inherits: dict = field(default_factory=dict, compare=False)   # target key -> [{"unit","relation","distance"}], nearest first

    @property
    def label(self):
        return f"{self.stage}#{self.index}"

    @property
    def target_keys(self):
        return tuple(unit.unit_key for unit in self.targets)

    @property
    def context_keys(self):
        return tuple(unit.unit_key for unit in self.context)

    @property
    def known_keys(self):
        return set(self.target_keys) | set(self.context_keys)

    @property
    def sections(self):
        return sorted({unit.section_id for unit in self.targets})


def neighbours(inventory, unit):
    """The previous and next non-structural unit in the same section (they often hold the scope or the exception)."""
    found = []
    for step in (-1, 1):
        position = unit.ordinal - 1 + step
        while 0 <= position < len(inventory.units) and inventory.units[position].structural:
            position += step
        if 0 <= position < len(inventory.units) and inventory.units[position].section_id == unit.section_id:
            found.append(inventory.units[position])
    return found


MAX_INHERITS = 8


def inherits_map(inventory, targets):
    return {unit.unit_key: inventory.inheritance(unit)[:MAX_INHERITS] for unit in targets}


def build_batch(inventory, stage, index, targets, with_neighbours=True):
    """Batch for exactly these target units, with the context they need (deduplicated, in document order).

    Besides the units a target depends on (heading chain, list intro, table header, parents) and its neighbours, a target that
    states an obligation also brings the units that depend on it (the list items it introduces, the rows under a header that
    says "wajib"): without them the model cannot write the rule. Not for CLASSIFY, which only needs a label.
    """
    targets = tuple(sorted(targets, key=lambda unit: unit.ordinal))
    target_keys = {unit.unit_key for unit in targets}
    wanted = {}
    for unit in targets:
        for context in inventory.context_of(unit):
            wanted[context.unit_key] = context
        if with_neighbours:
            for context in neighbours(inventory, unit):
                wanted[context.unit_key] = context
        for link in inventory.inheritance(unit):            # the inherited chain is always context, never cut
            wanted[link["unit"]] = inventory.get(link["unit"])
        if unit.cue and stage != "CLASSIFY":
            for context in inventory.dependents_of(unit):
                wanted[context.unit_key] = context
    context = tuple(sorted((u for k, u in wanted.items() if k not in target_keys), key=lambda unit: unit.ordinal))
    tokens = sum(unit_tokens(u) for u in targets) + sum(unit_tokens(u) for u in context)
    return Batch(stage, index, targets, context, tokens, False, inherits_map(inventory, targets))


def make_batches(inventory, stage, targets, max_units, budget_tokens, with_neighbours=True):
    """Greedy batches in the order given (document order unless the caller sorted by priority).

    A batch is closed when adding the next target would pass max_units or the token budget. Context is counted once per batch.
    """
    batches, current = [], []

    def close():
        if current:
            batch = build_batch(inventory, stage, len(batches) + 1, current, with_neighbours)
            batches.append(replace(batch, oversize=len(batch.targets) == 1 and batch.estimated_tokens > budget_tokens))
            current.clear()

    for unit in targets:
        if current:
            trial = build_batch(inventory, stage, 0, [*current, unit], with_neighbours)
            if len(current) >= max_units or trial.estimated_tokens > budget_tokens:
                close()
        current.append(unit)
    close()
    return batches


def split_batch(inventory, batch):
    """Two smaller batches of the same stage (halves of the targets), or [] when the batch has a single target."""
    if len(batch.targets) < 2:
        return []
    middle = len(batch.targets) // 2
    halves = (batch.targets[:middle], batch.targets[middle:])
    return [build_batch(inventory, batch.stage, batch.index, half) for half in halves]


def restrict_batch(inventory, batch, target_keys):
    """The same batch limited to some of its targets (used for a targeted retry)."""
    wanted = set(target_keys)
    return build_batch(inventory, batch.stage, batch.index, [u for u in batch.targets if u.unit_key in wanted])
