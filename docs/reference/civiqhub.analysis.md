# `civiqhub.analysis`

The optional bridge to the engine `civiqhub-selene`. Install it with `pip install "civiqhub[selene]"`. `import civiqhub.analysis` does not load the engine; {py:func}`~civiqhub.read_agora` does, when it runs.

```python
import civiqhub

print(callable(civiqhub.read_agora))
print(civiqhub.AgoraReading.__name__)
```

```text
True
AgoraReading
```

<!-- not run: needs civiqhub-selene -->

```python
import civiqhub

project = civiqhub.make_project()
reading = civiqhub.read_agora(project.proposals[0].agora, seed=0)
print(reading.sdk_version, reading.engine_version)
print(reading.verdict_of(project.proposals[0]).name)
```

```{eval-rst}
.. automodule:: civiqhub.analysis
```
