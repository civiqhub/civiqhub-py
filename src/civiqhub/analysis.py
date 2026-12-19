# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Optional bridge from the SDK to the engine ``civiqhub-selene``.

:func:`read_agora` sends the vote counts of one or more :class:`~civiqhub.agora.Agora`
views to the Agora estimator of the engine (imported there as ``AgoraEstimator``),
and returns an :class:`AgoraReading`: the engine ``Result``, the Agoras that were
read, and what it takes to compute the result again. The SDK still holds no formula:
Leik's ordinal transport metric lives in the engine.

This module does not import ``civiqhub_selene`` at load time. The engine is imported
only when :func:`read_agora` runs, and only if the extra ``civiqhub[selene]`` is
installed. ``import civiqhub`` and ``import civiqhub.analysis`` therefore load the
standard library only.
"""

from dataclasses import dataclass
from importlib import import_module
from typing import Any

from .agora import Agora, AgoraTree
from .dataset import Dataset
from .entities import Project, Proposal
from .errors import MissingExtraError, NotFoundError

__all__ = ["AgoraReading", "read_agora"]

_MISSING_ENGINE = (
    "Reading an Agora needs the engine civiqhub-selene, which is not installed "
    "or does not provide civiqhub_selene.ordinal.verdicts. Install the extra "
    'civiqhub[selene]: pip install "civiqhub[selene]".'
)


def _require_engine() -> tuple[Any, Any, Any]:
    # Lazy equivalent of: from civiqhub_selene.ordinal import Agora as AgoraEstimator
    try:
        import_module("civiqhub_selene.ordinal.verdicts")
        ordinal = import_module("civiqhub_selene.ordinal")
        AgoraEstimator = ordinal.Agora  # noqa: N806
        vote_counts = ordinal.VoteCounts
        histograms = ordinal.Histograms
    except (ImportError, AttributeError) as error:
        raise MissingExtraError(_MISSING_ENGINE) from error
    return AgoraEstimator, vote_counts, histograms


def _agoras_of(target: Agora | AgoraTree | Project) -> tuple[Agora, ...]:
    if isinstance(target, Agora):
        return (target,)
    if isinstance(target, AgoraTree):
        return target.nodes()
    if isinstance(target, Project):
        seen: set[str] = set()
        nodes: list[Agora] = []
        for proposal in target.dataset.proposals:
            if proposal.project_id != target.id:
                continue
            agora = proposal.agora
            if agora.id in seen:
                continue
            seen.add(agora.id)
            nodes.append(agora)
        return tuple(nodes)
    raise TypeError(
        f"read_agora reads an Agora, an AgoraTree or a Project; got {type(target).__name__}."
    )


def _dataset_of(target: Agora | AgoraTree | Project) -> Dataset:
    if isinstance(target, AgoraTree):
        return target.root.dataset
    return target.dataset


@dataclass(frozen=True, kw_only=True)
class AgoraReading:
    """The engine's reading of one or more Agoras, with what it takes to redo it.

    It carries no formula. The verdicts are those of the engine: one ``ItemVerdict``
    per Agora, on the vote counts of the Revision that Agora views. Two readings of
    the same dataset with the same settings and the same seed are the same
    computation: :attr:`computation_fingerprint` is the fingerprint of the engine
    ``Result``.

    Args:
        as_of: The instant of the dataset, in ISO 8601 and in UTC.
        dataset_fingerprint: The fingerprint of the dataset that was read.
        sdk_version: The version of this package when the reading was made.
        engine_version: The version of ``civiqhub-selene`` when the reading was made.
            It is stored apart from the engine provenance: that provenance's
            fingerprint leaves ``engine_version`` out.
        result: The engine ``Result``. Its provenance holds the method, the
            settings, the seed, the input fingerprint and the lineage.
        nodes: The Agoras that were sent to the engine, in the order they were
            sent.
    """

    as_of: str
    dataset_fingerprint: str
    sdk_version: str
    engine_version: str
    result: Any
    nodes: tuple[Agora, ...]

    @property
    def computation_fingerprint(self) -> str:
        """The fingerprint of the engine computation, 16 hexadecimal characters.

        The same dataset, the same settings and the same seed give the same
        fingerprint. It is the fingerprint of :attr:`result`.
        """
        fingerprint: str = self.result.fingerprint()
        return fingerprint

    @property
    def lineage(self) -> tuple[str, ...]:
        """The lineage recorded on the engine result, including the dataset fingerprint."""
        lineage: tuple[str, ...] = self.result.provenance.lineage
        return lineage

    @property
    def verdicts(self) -> tuple[Any, ...]:
        """The ``ItemVerdict`` of each node, in the order of :attr:`nodes`.

        Empty when the engine result has no value.
        """
        if not self.result.is_available:
            return ()
        items: tuple[Any, ...] = self.result.value.items
        return items

    def verdict_of(self, target: Agora | Proposal | str) -> Any:
        """Return the ``ItemVerdict`` of one node of this reading.

        Args:
            target: The Agora that was read, its Proposal, the Proposal id, or the
                Revision id that was sent to the engine (the id of the Revision
                voted on, never the Proposal id as a name).

        Raises:
            NotFoundError: No node of this reading matches ``target``.
        """
        name = self._name_of(target)
        for item in self.verdicts:
            if item.name == name:
                return item
        raise NotFoundError(f"No ItemVerdict has the name {name!r} in this reading.")

    def _name_of(self, target: Agora | Proposal | str) -> str:
        if isinstance(target, Agora):
            return target.revision.id
        if isinstance(target, Proposal):
            return self._agora_of_proposal(target.id).revision.id
        for item in self.verdicts:
            if item.name == target:
                return target
        return self._agora_of_proposal(target).revision.id

    def _agora_of_proposal(self, proposal_id: str) -> Agora:
        for agora in self.nodes:
            if agora.id == proposal_id:
                return agora
        raise NotFoundError(f"No Agora has the proposal id {proposal_id!r} in this reading.")


def read_agora(
    target: Agora | AgoraTree | Project,
    *,
    rule: Any = None,
    certainty: float = 0.80,
    min_votes: int = 0,
    draws: int = 400,
    kept_samples: int = 48,
    seed: int = 0,
) -> AgoraReading:
    """Read the vote counts of ``target`` with the engine's Agora estimator.

    Each Agora is sent as engine ``VoteCounts`` whose ``name`` is the id of the
    Revision that Agora views, never the Proposal id, so that the verdict of a
    node is the same whether it is computed alone, with its
    :class:`~civiqhub.agora.AgoraTree`, or with the whole
    :class:`~civiqhub.entities.Project`. The engine is seeded
    per item from ``seed`` and that name.

    The function reads :attr:`~civiqhub.agora.Agora.vote_counts` only. It does not
    read individual votes or identities, so it works at the aggregated level and
    at the pseudonymised level, and it never raises
    :class:`~civiqhub.errors.ExposureError`.

    Args:
        target: One Agora, an AgoraTree, or a Project. A Project contributes every
            Proposal of that Project at its current Revision, in the order of the
            dataset rows, without duplicates.
        rule: The engine ``VerdictRule``, or ``None`` for the engine default.
        certainty: The certainty from which a verdict is called rather than
            uncertain.
        min_votes: The number of votes below which an item is waiting.
        draws: The number of posterior positions behind the certainty.
        kept_samples: How many posterior positions each item keeps.
        seed: Seed of every random draw of the engine, a non-negative integer.

    Raises:
        MissingExtraError: The extra ``civiqhub[selene]`` is not installed, or the
            installed engine does not provide ``civiqhub_selene.ordinal.verdicts``.
        TypeError: ``target`` is not an Agora, an AgoraTree or a Project.
    """
    from civiqhub import __version__ as sdk_version

    nodes = _agoras_of(target)
    dataset = _dataset_of(target)
    agora_estimator, engine_vote_counts, histograms_cls = _require_engine()
    fingerprint = dataset.fingerprint()
    items = tuple(
        engine_vote_counts(agora.vote_counts.counts, name=agora.revision.id) for agora in nodes
    )
    data = histograms_cls(items, lineage=(f"dataset:{fingerprint}",))
    settings: dict[str, Any] = {
        "certainty": certainty,
        "min_votes": min_votes,
        "draws": draws,
        "kept_samples": kept_samples,
    }
    if rule is not None:
        settings["rule"] = rule
    result = agora_estimator(**settings).estimate(data, seed=seed)
    return AgoraReading(
        as_of=dataset.as_of,
        dataset_fingerprint=fingerprint,
        sdk_version=sdk_version,
        engine_version=result.provenance.engine_version,
        result=result,
        nodes=nodes,
    )
