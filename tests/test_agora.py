# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Agora and AgoraTree: a frozen read-only view of a Proposal at one Revision."""

import dataclasses
import socket
import urllib.request
from typing import Any

import pytest

import civiqhub
from civiqhub.agora import Agora, AgoraTree
from civiqhub.dataset import Dataset
from civiqhub.entities import Amendment
from civiqhub.errors import ExposureError, NotFoundError
from civiqhub.values import Exposure, VoteCounts
from support import PARTICIPATION, minimal_rows, pseudonymised_rows, reference_rows


def reference() -> Dataset:
    """Return a new dataset built from the reference rows."""
    return Dataset(reference_rows())


def chain_rows(depth: int) -> dict[str, Any]:
    """Return aggregated rows of a single chain of Amendments, of this depth.

    The root is ``p-0000``. The Amendment at depth ``k`` is ``p-{k:04d}``.
    """
    rows = minimal_rows()
    rows["participation"] = [{**PARTICIPATION, "n_proposals": 1, "n_amendments": depth}]
    proposals: list[dict[str, Any]] = []
    revisions: list[dict[str, Any]] = []
    amendments: list[dict[str, Any]] = []
    for index in range(depth + 1):
        proposal_id = f"p-{index:04d}"
        revision_id = f"{proposal_id}.r1"
        proposals.append({"id": proposal_id, "project_id": "budget-2027"})
        revisions.append(
            {
                "id": revision_id,
                "proposal_id": proposal_id,
                "number": 1,
                "affirmation": proposal_id,
            }
        )
        if index > 0:
            parent_id = f"p-{index - 1:04d}"
            amendments.append(
                {
                    "id": f"am-{index:04d}",
                    "proposal_id": proposal_id,
                    "target_proposal_id": parent_id,
                    "target_revision_id": f"{parent_id}.r1",
                    "status": "open",
                }
            )
    rows["proposals"] = proposals
    rows["revisions"] = revisions
    rows["amendments"] = amendments
    return rows


def test_agora_and_agora_tree_are_exported_by_the_package() -> None:
    assert civiqhub.Agora is Agora
    assert civiqhub.AgoraTree is AgoraTree
    assert {"Agora", "AgoraTree"} <= set(civiqhub.__all__)


def test_children_match_the_agoras_of_the_amendments() -> None:
    proposal = reference().proposals["p-01"]
    assert proposal.agora.children == tuple(amendment.agora for amendment in proposal.amendments)


def test_a_root_with_no_amendment_has_an_empty_tree() -> None:
    proposal = reference().proposals["p-03"]
    agora = proposal.agora
    assert agora.parent is None
    assert agora.children == ()
    assert agora.stale_children == ()
    assert agora.depth == 0
    assert agora.path == "/p-03"
    assert [item.id for item in agora.walk()] == ["p-03"]
    tree = AgoraTree(agora)
    assert tree.nodes() == (agora,)
    assert tree.edges() == []
    assert tree.order_bottom_up() == (agora,)
    assert tree.stale_children == ()
    assert tree.find("p-03") == agora


def test_an_amendment_of_an_amendment_has_a_parent_and_a_path() -> None:
    dataset = reference()
    p01, p05, p06 = dataset.proposals["p-01"], dataset.proposals["p-05"], dataset.proposals["p-06"]
    assert isinstance(p06, Amendment)
    child = p06.agora
    assert child.parent == p05.agora
    assert child.parent is not None
    assert child.parent.parent == p01.agora
    assert child.depth == 2
    assert child.path == "/p-01/p-05/p-06"
    assert p05.agora.depth == 1
    assert p05.agora.path == "/p-01/p-05"


def test_sibling_amendments_keep_the_order_of_the_rows() -> None:
    proposal = reference().proposals["p-01"]
    assert [child.id for child in proposal.agora.children] == ["p-04", "p-05"]
    walked = [agora.id for agora in proposal.agora.walk()]
    assert walked == ["p-01", "p-04", "p-05", "p-06"]


def test_a_stale_amendment_is_listed_among_stale_children() -> None:
    dataset = reference()
    p01, p05, p06 = dataset.proposals["p-01"], dataset.proposals["p-05"], dataset.proposals["p-06"]
    assert isinstance(p06, Amendment)
    assert p06.is_stale
    assert p01.agora.stale_children == ()
    assert p05.agora.stale_children == (p06.agora,)
    assert AgoraTree(p01.agora).stale_children == (p06.agora,)
    assert p06.agora in p05.agora.children


def test_agora_at_views_the_chosen_revision() -> None:
    proposal = reference().proposals["p-01"]
    first, current = proposal.revisions[0], proposal.current_revision
    at_first = proposal.agora_at(first)
    at_current = proposal.agora_at(current)
    assert proposal.agora == at_current
    assert at_first != at_current
    assert at_first.revision is first
    assert at_first.vote_counts == VoteCounts((0, 1, 0, 1, 0))
    assert at_current.vote_counts == VoteCounts((1, 0, 0, 1, 1))
    assert at_first.children == proposal.agora.children


def test_agora_at_refuses_a_revision_of_another_proposal() -> None:
    dataset = reference()
    proposal = dataset.proposals["p-01"]
    other = dataset.proposals["p-02"].current_revision
    with pytest.raises(NotFoundError, match="is not a revision of the proposal 'p-01'"):
        proposal.agora_at(other)


def test_the_agora_constructor_refuses_an_unknown_proposal() -> None:
    dataset = reference()
    with pytest.raises(NotFoundError, match="No proposal has the id 'p-99'"):
        Agora(id="p-99", dataset=dataset, revision_id="p-01.r2")


def test_the_agora_constructor_refuses_an_unknown_revision() -> None:
    dataset = reference()
    with pytest.raises(NotFoundError, match="is not a revision of the proposal 'p-01'"):
        Agora(id="p-01", dataset=dataset, revision_id="p-01.r9")


def test_the_agora_constructor_refuses_a_revision_of_another_proposal() -> None:
    dataset = reference()
    with pytest.raises(NotFoundError, match="is not a revision of the proposal 'p-01'"):
        Agora(id="p-01", dataset=dataset, revision_id="p-02.r1")


def test_two_agoras_are_equal_by_class_proposal_revision_and_dataset() -> None:
    dataset = reference()
    proposal = dataset.proposals["p-01"]
    first = Agora.of(proposal)
    again = Agora.of(proposal, proposal.current_revision)
    assert first == again
    assert hash(first) == hash(again)
    other = Dataset(reference_rows()).proposals["p-01"].agora
    assert first != other
    assert first != proposal.agora_at(proposal.revisions[0])
    assert first != proposal


def test_an_agora_is_frozen() -> None:
    agora = reference().proposals["p-01"].agora
    with pytest.raises(dataclasses.FrozenInstanceError):
        agora.revision_id = "p-01.r1"  # type: ignore[misc]


def test_repr_shows_the_proposal_id_and_the_revision_number() -> None:
    assert repr(reference().proposals["p-01"].agora) == "Agora('p-01', 'r2')"


def test_an_agora_is_readable_when_aggregated() -> None:
    dataset = reference()
    assert dataset.exposure is Exposure.AGGREGATED
    agora = dataset.proposals["p-01"].agora
    assert agora.vote_counts == VoteCounts((1, 0, 0, 1, 1))
    assert agora.arguments.ids == ("arg-1", "arg-2", "arg-3", "arg-4", "arg-5", "arg-6")
    assert agora.parent is None
    _ = agora.children, agora.stale_children, agora.depth, agora.path
    list(agora.walk())
    tree = AgoraTree(agora)
    _ = tree.nodes(), tree.edges(), tree.order_bottom_up(), tree.stale_children
    tree.find("p-06")
    with pytest.raises(ExposureError, match="needs individual votes"):
        _ = agora.votes
    with pytest.raises(ExposureError, match="needs individual votes"):
        _ = agora.proposal.author


def test_an_agora_does_not_read_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("reading an Agora tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    agora = Dataset(reference_rows()).proposals["p-01"].agora
    list(agora.walk())
    tree = AgoraTree(agora)
    assert tree.edges() == [("p-01", "p-04"), ("p-01", "p-05"), ("p-05", "p-06")]
    assert [item.id for item in tree.order_bottom_up()] == ["p-04", "p-06", "p-05", "p-01"]


def test_find_raises_when_the_proposal_is_outside_the_tree() -> None:
    tree = AgoraTree(reference().proposals["p-01"].agora)
    with pytest.raises(NotFoundError, match="No Agora has the proposal id 'p-02'"):
        tree.find("p-02")


def test_an_agora_tree_indexes_nodes_once() -> None:
    agora = reference().proposals["p-01"].agora
    tree = AgoraTree(agora)
    nodes = tree.nodes()
    assert nodes is tree.nodes()
    assert all(tree.find(node.id) is node for node in nodes)
    assert AgoraTree(agora) == tree
    assert AgoraTree(reference().proposals["p-02"].agora) != tree
    assert tree.find("p-06") is nodes[3]


def test_a_tree_of_depth_1000_is_walked_without_recursion() -> None:
    root = Dataset(chain_rows(1000)).proposals["p-0000"].agora
    walked = list(root.walk())
    assert len(walked) == 1001
    assert walked[0].id == "p-0000"
    assert walked[0].depth == 0
    assert walked[-1].id == "p-1000"
    assert walked[-1].depth == 1000
    assert walked[-1].path == "/" + "/".join(f"p-{index:04d}" for index in range(1001))
    tree = AgoraTree(root)
    assert tree.nodes() is tree.nodes()
    assert len(tree.nodes()) == 1001
    assert len(tree.edges()) == 1000
    assert tree.edges()[0] == ("p-0000", "p-0001")
    assert tree.edges()[-1] == ("p-0999", "p-1000")
    bottom_up = tree.order_bottom_up()
    assert bottom_up[0].id == "p-1000"
    assert bottom_up[-1].id == "p-0000"
    assert tree.find("p-1000") is tree.nodes()[-1]
    assert tree.find("p-1000") == walked[-1]


def test_votes_are_those_of_the_revision_when_pseudonymised() -> None:
    proposal = Dataset(pseudonymised_rows()).proposals["p-01"]
    assert [vote.score for vote in proposal.agora.votes] == [2, -2, 1]
    assert [vote.score for vote in proposal.agora_at(proposal.revisions[0]).votes] == [1, -1]


def test_an_agora_is_not_a_row_of_the_dataset() -> None:
    dataset = reference()
    rows = dataset.to_dict()
    assert "agora" not in rows
    assert "agoras" not in rows
    assert dataset.proposals["p-01"].agora.id == "p-01"
