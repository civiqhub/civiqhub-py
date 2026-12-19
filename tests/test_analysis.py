# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""The optional bridge ``civiqhub.analysis``: lazy import, and the engine when installed."""

import socket
import tomllib
import urllib.request
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest

import civiqhub
import civiqhub.analysis
from civiqhub.agora import AgoraTree
from civiqhub.analysis import AgoraReading, read_agora
from civiqhub.dataset import Dataset
from civiqhub.errors import ExposureError, MissingExtraError, NotFoundError
from support import pseudonymised_rows, reference_rows
from test_guarantees import modules_after


def _engine_is_absent(names: set[str]) -> bool:
    return not any(
        name == "civiqhub_selene" or name.startswith("civiqhub_selene.") for name in names
    )


def _engine_module(name: str) -> Any:
    return import_module(name)


ROOT = Path(__file__).resolve().parents[1]


def reference() -> Dataset:
    """Return a new aggregated dataset built from the reference rows."""
    return Dataset(reference_rows())


def test_the_selene_extra_tracks_develop_and_the_core_stays_empty() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["dependencies"] == []
    assert project["optional-dependencies"]["selene"] == [
        "civiqhub-selene @ git+https://github.com/civiqhub/civiqhub-selene.git@develop"
    ]


def test_agora_reading_and_read_agora_are_exported_by_the_package() -> None:
    assert civiqhub.AgoraReading is AgoraReading
    assert civiqhub.read_agora is read_agora
    assert {"AgoraReading", "read_agora"} <= set(civiqhub.__all__)
    assert "AgoraEstimator" not in civiqhub.__all__
    assert not hasattr(civiqhub, "AgoraEstimator")
    assert "AgoraEstimator" not in civiqhub.analysis.__all__


def test_import_civiqhub_does_not_load_the_engine() -> None:
    added = modules_after("import civiqhub") - modules_after("")
    assert "civiqhub" in added
    assert "civiqhub_selene" not in added
    assert _engine_is_absent(added)


def test_import_analysis_does_not_load_the_engine() -> None:
    added = modules_after("import civiqhub.analysis") - modules_after("")
    assert "civiqhub.analysis" in added
    assert "civiqhub_selene" not in added
    assert _engine_is_absent(added)


def test_read_agora_raises_when_the_engine_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str, package: str | None = None) -> Any:
        raise ImportError(f"No module named {name!r}")

    monkeypatch.setattr(civiqhub.analysis, "import_module", missing)
    agora = reference().proposals["p-01"].agora
    with pytest.raises(MissingExtraError, match="civiqhub\\[selene\\]") as raised:
        read_agora(agora)
    assert "civiqhub-selene" in str(raised.value)
    assert 'pip install "civiqhub[selene]"' in raised.value.hint


def test_read_agora_refuses_a_target_that_is_not_an_agora() -> None:
    with pytest.raises(TypeError, match="Agora, an AgoraTree or a Project"):
        read_agora("p-01")  # type: ignore[arg-type]


def test_verdict_of_raises_when_the_node_is_outside_the_reading() -> None:
    reading = AgoraReading(
        as_of="2026-11-16T09:00:00Z",
        dataset_fingerprint="0" * 16,
        sdk_version=civiqhub.__version__,
        engine_version="0.4.0.dev0",
        result=_UnavailableResult(),
        nodes=(),
    )
    with pytest.raises(NotFoundError, match="No Agora has the proposal id 'p-01'"):
        reading.verdict_of("p-01")


class _UnavailableResult:
    """A stand-in for an engine Result with no value, used without the engine."""

    is_available = False
    provenance = type("Provenance", (), {"engine_version": "0.4.0.dev0", "lineage": ()})()

    def fingerprint(self) -> str:
        return "a" * 16


def _place(item: Any) -> tuple[object, ...]:
    """The fields of an ItemVerdict that must not change with the scale of the call."""
    return (item.weights, item.verdict, item.certainty, item.probabilities, item.call)


@pytest.mark.engine
def test_the_same_dataset_and_seed_give_the_same_fingerprint() -> None:
    pytest.importorskip("civiqhub_selene.ordinal.verdicts")
    agora = reference().proposals["p-01"].agora
    first = read_agora(agora, seed=3)
    again = read_agora(agora, seed=3)
    other_seed = read_agora(agora, seed=4)
    assert first.result == again.result
    assert first.computation_fingerprint == again.computation_fingerprint
    assert first.computation_fingerprint == first.result.fingerprint()
    assert first.computation_fingerprint != other_seed.computation_fingerprint


@pytest.mark.engine
def test_the_verdict_of_a_node_does_not_depend_on_the_scale() -> None:
    pytest.importorskip("civiqhub_selene.ordinal.verdicts")
    dataset = reference()
    proposal = dataset.proposals["p-06"]
    tree = AgoraTree(dataset.proposals["p-01"].agora)
    project = dataset.project()
    seed = 11
    alone = read_agora(proposal.agora, seed=seed)
    in_tree = read_agora(tree, seed=seed)
    in_project = read_agora(project, seed=seed)
    assert _place(alone.verdict_of(proposal.agora)) == _place(in_tree.verdict_of(proposal))
    assert _place(alone.verdict_of(proposal.id)) == _place(in_project.verdict_of(proposal.agora))
    assert _place(in_tree.verdict_of(proposal.current_revision.id)) == _place(
        in_project.verdict_of(proposal.current_revision.id)
    )
    assert alone.verdict_of(proposal).name == proposal.current_revision.id
    assert alone.verdict_of(proposal).name != proposal.id


@pytest.mark.engine
def test_read_agora_works_when_aggregated_without_exposure_error() -> None:
    pytest.importorskip("civiqhub_selene.ordinal.verdicts")
    dataset = reference()
    assert dataset.exposure is civiqhub.Exposure.AGGREGATED
    reading = read_agora(dataset.project(), seed=0)
    assert len(reading.nodes) == len(dataset.proposals)
    with pytest.raises(ExposureError):
        _ = dataset.proposals["p-01"].agora.votes
    assert reading.verdict_of("p-01").votes == dataset.proposals["p-01"].vote_counts.total


@pytest.mark.engine
def test_read_agora_works_when_pseudonymised_without_reading_votes() -> None:
    pytest.importorskip("civiqhub_selene.ordinal.verdicts")
    dataset = Dataset(pseudonymised_rows())
    reading = read_agora(dataset.project(), seed=0)
    proposal = dataset.proposals["p-01"]
    assert reading.verdict_of(proposal).votes == proposal.vote_counts.total
    assert reading.verdict_of(proposal).name == proposal.current_revision.id


@pytest.mark.engine
def test_zero_votes_wait_without_a_verdict() -> None:
    pytest.importorskip("civiqhub_selene.ordinal.verdicts")
    proposal = reference().proposals["p-03"]
    assert proposal.vote_counts.total == 0
    item = read_agora(proposal.agora, seed=0).verdict_of(proposal.agora)
    assert item.weights is None
    assert item.verdict is None
    assert item.call == "waiting"


@pytest.mark.engine
def test_the_reading_records_versions_as_of_fingerprint_and_lineage() -> None:
    pytest.importorskip("civiqhub_selene.ordinal.verdicts")
    selene = _engine_module("civiqhub_selene")

    dataset = reference()
    reading = read_agora(dataset.proposals["p-01"].agora, seed=0)
    assert reading.sdk_version == civiqhub.__version__
    assert reading.engine_version == selene.__version__
    assert reading.engine_version == reading.result.provenance.engine_version
    assert reading.as_of == dataset.as_of
    assert reading.dataset_fingerprint == dataset.fingerprint()
    assert reading.lineage == (f"dataset:{dataset.fingerprint()}",)
    assert reading.result.provenance.lineage == reading.lineage


@pytest.mark.engine
def test_the_settings_are_sent_to_the_engine() -> None:
    pytest.importorskip("civiqhub_selene.ordinal.verdicts")
    ordinal = _engine_module("civiqhub_selene.ordinal")
    verdict_rule = ordinal.VerdictRule

    agora = reference().proposals["p-01"].agora
    rule = verdict_rule(debate_threshold=0.55, neutral_band=0.10)
    reading = read_agora(
        agora,
        rule=rule,
        certainty=0.70,
        min_votes=2,
        draws=20,
        kept_samples=5,
        seed=9,
    )
    params = dict(reading.result.provenance.parameters)
    assert params["certainty"] == 0.70
    assert params["min_votes"] == 2
    assert params["draws"] == 20
    assert params["kept_samples"] == 5
    assert params["rule"][0] == ("type", "VerdictRule")
    nested = dict(params["rule"][1:])
    assert nested["debate_threshold"] == 0.55
    assert nested["neutral_band"] == 0.10
    assert reading.result.provenance.seed == 9


@pytest.mark.engine
def test_read_agora_does_not_read_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("civiqhub_selene.ordinal.verdicts")

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("reading an Agora with the engine tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    dataset = Dataset(pseudonymised_rows())
    reading = read_agora(AgoraTree(dataset.proposals["p-01"].agora), seed=0)
    assert reading.verdict_of("p-06").name == "p-06.r1"
