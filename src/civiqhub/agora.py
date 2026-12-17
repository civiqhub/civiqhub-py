# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Read-only views of a Proposal at one Revision, and the tree they form.

Besides the word itself, Agora is a recursive acronym: AGORA stands for
"Agora Gathers Opinions to Rule on Amendments". An :class:`Agora` is the
deliberation attached to **one** Proposal: that Proposal at one Revision, the
Arguments on it, the vote counts of that Revision, and the Agoras of the Amendments
that target it. An :class:`AgoraTree` is the tree of those Agoras from a root.

An Agora is a view, not a row of :data:`~civiqhub.dataset.FORMAT`. It is built on
demand from the indexes of the :class:`~civiqhub.dataset.Dataset`. Its id is the id of
its Proposal. Two Agoras are equal when they have the same class, the same Proposal
id, the same Revision id and the same dataset.

The classes live in this module, apart from the stored objects of the product, so
that a rename of the name Agora stays in one file.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import ClassVar

from .entities import Amendment, Argument, Entity, Proposal, Revision, Vote
from .errors import NotFoundError
from .listing import Listing
from .values import VoteCounts

__all__ = ["Agora", "AgoraTree"]


@dataclass(frozen=True, kw_only=True, eq=False, repr=False)
class Agora(Entity):
    """A frozen, read-only view of a Proposal at one Revision.

    Besides the word itself, Agora is a recursive acronym: AGORA stands for
    "Agora Gathers Opinions to Rule on Amendments".

    It carries no formula and no verdict. Navigation uses the amendment indexes of the
    dataset, already checked for acyclicity when the dataset was built. ``repr`` shows
    the Proposal id and the Revision number, such as ``Agora('p-01', 'r2')``.

    Args:
        id: The id of the Proposal that this Agora views. It is the id of the Agora.
        dataset: The dataset that the Proposal comes from.
        revision_id: The id of the Revision that this Agora views.
    """

    revision_id: str

    #: The name of an Agora in messages.
    noun: ClassVar[str] = "agora"

    def __post_init__(self) -> None:
        proposal = self.dataset.proposals.get(self.id)
        if proposal is None:
            raise NotFoundError(f"No proposal has the id {self.id!r} in this dataset.")
        if proposal.revisions.get(self.revision_id) is None:
            raise NotFoundError(
                f"The revision {self.revision_id!r} is not a revision of the proposal "
                f"{self.id!r} in this dataset."
            )

    def _label(self) -> str:
        return f"r{self.revision.number}"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Agora):
            return NotImplemented
        return (
            type(self) is type(other)
            and self.id == other.id
            and self.revision_id == other.revision_id
            and self.dataset is other.dataset
        )

    def __hash__(self) -> int:
        return hash((type(self).__name__, self.id, self.revision_id))

    @classmethod
    def of(cls, proposal: Proposal, revision: Revision | None = None) -> "Agora":
        """Return the Agora of a Proposal at a Revision, the current one by default.

        Args:
            proposal: The Proposal to view.
            revision: The Revision to view. Without it, the current Revision of the
                Proposal is used.

        Raises:
            NotFoundError: ``revision`` is not a Revision of this Proposal in this
                dataset.
        """
        if revision is None:
            chosen = proposal.current_revision
        elif revision.dataset is not proposal.dataset or revision.proposal_id != proposal.id:
            raise NotFoundError(
                f"The revision {revision.id!r} is not a revision of the proposal "
                f"{proposal.id!r} in this dataset."
            )
        else:
            chosen = revision
        return cls(id=proposal.id, dataset=proposal.dataset, revision_id=chosen.id)

    @property
    def proposal(self) -> Proposal:
        """The Proposal that this Agora views."""
        return self.dataset.proposals[self.id]

    @property
    def revision(self) -> Revision:
        """The Revision that this Agora views."""
        return self.dataset.revisions[self.revision_id]

    @property
    def parent(self) -> "Agora | None":
        """The Agora of the target Proposal, or ``None`` when this Agora is a root.

        The parent is the Agora of the target at the target's current Revision.
        """
        proposal = self.proposal
        if not isinstance(proposal, Amendment):
            return None
        return proposal.target.agora

    @property
    def children(self) -> tuple["Agora", ...]:
        """The Agoras of the Amendments that target this Proposal, in the order of the
        rows.

        Each child is the Agora of that Amendment at its current Revision. Stale
        Amendments are included; :attr:`stale_children` lists them.
        """
        return tuple(amendment.agora for amendment in self.proposal.amendments)

    @property
    def stale_children(self) -> tuple["Agora", ...]:
        """The child Agoras whose Amendment is stale, in the order of :attr:`children`."""
        return tuple(
            amendment.agora for amendment in self.proposal.amendments if amendment.is_stale
        )

    @property
    def arguments(self) -> Listing[Argument]:
        """The Arguments on this Proposal, depth first: each one, then its replies."""
        return self.proposal.arguments

    @property
    def vote_counts(self) -> VoteCounts:
        """The vote counts of the Revision that this Agora views."""
        return self.revision.vote_counts

    @property
    def votes(self) -> Listing[Vote]:
        """The votes on the Revision that this Agora views.

        Raises:
            ExposureError: The dataset is aggregated. :attr:`vote_counts` stays readable.
        """
        self.dataset.require_individual_votes("agora.votes")
        return self.dataset._votes_on(self.revision_id)

    @property
    def depth(self) -> int:
        """How deep this Agora is in its tree: 0 at a root, 1 at a direct Amendment."""
        depth = 0
        current: Agora | None = self.parent
        while current is not None:
            depth += 1
            current = current.parent
        return depth

    @property
    def path(self) -> str:
        """The materialized path of this Agora, built from Proposal ids.

        It starts with a slash and names each Agora from the root to this one, such as
        ``/p-01/p-05/p-06``. It is computed on each read, from the amendment tree.
        """
        parts: list[str] = []
        current: Agora | None = self
        while current is not None:
            parts.append(current.id)
            current = current.parent
        parts.reverse()
        return "/" + "/".join(parts)

    def walk(self) -> Iterator["Agora"]:
        """Walk this Agora and its descendants, depth first, without recursion.

        Yields this Agora first, then each child and its descendants, in the order of
        :attr:`children`.
        """
        stack: list[Agora] = [self]
        while stack:
            agora = stack.pop()
            yield agora
            stack.extend(reversed(agora.children))


@dataclass(frozen=True)
class AgoraTree:
    """The tree of Agoras from one root, built from the amendment indexes.

    The parent-to-children index and the depth-first list of nodes are built once,
    iteratively, when the tree is created.

    Args:
        root: The Agora at the top of this tree. Its descendants are included.
    """

    root: Agora
    _nodes: tuple[Agora, ...] = field(init=False, repr=False, compare=False)
    _by_id: dict[str, Agora] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        nodes = tuple(self.root.walk())
        object.__setattr__(self, "_nodes", nodes)
        object.__setattr__(self, "_by_id", {agora.id: agora for agora in nodes})

    def nodes(self) -> tuple[Agora, ...]:
        """Return every Agora of this tree, this root first, then depth first."""
        return self._nodes

    def edges(self) -> list[tuple[str, str]]:
        """Return the graph of this tree as a list of ``(parent id, child id)``.

        The ids are opaque strings, and no object of the SDK is in the list, so that a
        graph library reads it as it is. The edges come in the order of :meth:`nodes`,
        each Agora with its children in the order of :attr:`Agora.children`.
        """
        return [(agora.id, child.id) for agora in self.nodes() for child in agora.children]

    def find(self, proposal_id: str) -> Agora:
        """Return the Agora of this tree whose Proposal has this id.

        Args:
            proposal_id: The id of the Proposal, which is the id of its Agora.

        Raises:
            NotFoundError: No Agora of this tree has this Proposal id.
        """
        found = self._by_id.get(proposal_id)
        if found is None:
            raise NotFoundError(f"No Agora has the proposal id {proposal_id!r} in this tree.")
        return found

    def order_bottom_up(self) -> tuple[Agora, ...]:
        """Return the Agoras from the leaves to the root, without recursion.

        Each Agora comes after its children. Sibling Agoras keep the order of
        :attr:`Agora.children`.
        """
        ordered: list[Agora] = []
        stack: list[tuple[Agora, bool]] = [(self.root, False)]
        while stack:
            agora, expanded = stack.pop()
            if expanded:
                ordered.append(agora)
                continue
            stack.append((agora, True))
            stack.extend((child, False) for child in reversed(agora.children))
        return tuple(ordered)

    @property
    def stale_children(self) -> tuple[Agora, ...]:
        """The descendant Agoras whose Amendment is stale, in the order of :meth:`nodes`."""
        return tuple(
            agora
            for agora in self.nodes()
            if agora is not self.root
            and isinstance(agora.proposal, Amendment)
            and agora.proposal.is_stale
        )
