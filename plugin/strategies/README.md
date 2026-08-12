# Local strategy plugins

Place optional local `*.py` strategy packs in this directory. Each file must expose:

```python
def strategies():
    return [(strategy_descriptor, strategy_factory)]
```

The factory receives the normalized parameter dictionary. Built-in strategy IDs cannot be overridden. A broken local file is isolated and reported in logs without preventing QuantCanvas from starting.

Installed Python packages can use the `quantcanvas.strategies` entry-point group with the same zero-argument callable contract. Set `QUANTCANVAS_STRATEGY_PLUGIN_DIR` to load a different local directory.
