<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="gen-ue-python-reqs: turns a requirements.txt into a hash-locked PythonRequirements block for an Unreal Engine .uplugin file">
</p>

<p align="center">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/python-3.8%2B-blue.svg" alt="Python 3.8+">
  <img src="https://img.shields.io/badge/dependencies-none-brightgreen.svg" alt="Zero dependencies">
</p>

Unreal Engine's `.uplugin` format lets a plugin declare a `PythonRequirements` block so the editor can provision an isolated Python environment for it — but writing that block by hand means manually pinning every version and typing out SHA-256 hashes for [Pip Strict Hash Checking](https://pip.pypa.io/en/stable/topics/secure-installs/). `gen-ue-python-reqs` does that step for you: point it at a normal `requirements.txt` and it produces the pinned, hash-locked JSON block Unreal expects, using only the Python standard library.

## Quick start

Given a `requirements.txt`:

```text
requests==2.31.0
six>=1.16.0
```

Run:

```bash
python generate_uplugin_python_reqs.py requirements.txt
```

You get back a ready-to-paste `PythonRequirements` block:

```json
[
    {
        "Platform": "All",
        "Requirements": [
            "requests==2.31.0 --hash=sha256:58cd2187c01e70e6e26505bca751777aa9f2ee0b7f4300988b709f44e013003f --hash=sha256:942c5a758f98d790eaed1a29cb6eefc7ffb0d1cf7af05c3d2791656dbd6ad1e1",
            "six==1.16.0 --hash=sha256:8abb2f1d86890a2dfb989f9a77cfcfd3e47c2a354b01111771326f8aa26e0254 --hash=sha256:1e61c37477a1626458e36f7b1d82aa5c9b094fa4802892072e49de9c60c4c926"
        ]
    }
]
```

Or skip the copy/paste and update the `.uplugin` file directly:

```bash
python generate_uplugin_python_reqs.py requirements.txt --update MyPlugin.uplugin
```

## How it works

<p align="center">
  <img src="./assets/readme/workflow.svg" width="100%" alt="Pipeline diagram: parse requirements.txt, resolve the version, fetch SHA-256 digests from PyPI, then emit a pinned and hashed requirement line, optionally written into a .uplugin file">
</p>

1. **Parse** — reads `requirements.txt`, normalizes each package name ([PEP 503](https://peps.python.org/pep-0503/)), and strips version specifiers and environment markers. Comments, blank lines, and `-r`/`-i`/`--index-url` flags are skipped.
2. **Resolve** — an `==` pin is used verbatim; a range (`>=`, `<=`, `~=`, …) resolves to the lowest release that satisfies it; an unconstrained name resolves to the newest non-yanked stable release.
3. **Fetch hashes** — queries the [PyPI JSON API](https://pypi.org/pypi/) (or a custom index via `--index-url`) for every release file's SHA-256 digest.
4. **Pin + hash** — emits one `pkg==version --hash=sha256:… --hash=sha256:…` line per package, with one `--hash` entry per release file (sdist and every wheel).
5. **(optional) Update in place** — `--update plugin.uplugin` writes the resulting block straight into that file's `PythonRequirements` field instead of printing it.

## CLI reference

| Argument | Default | Description |
| --- | --- | --- |
| `requirements_txt` | — | Path to the `requirements.txt` file to convert. |
| `--platform {All,Linux,Mac,Win64}` | `All` | `Platform` value for the emitted block. |
| `--index-url URL` | PyPI | Query this index instead of `pypi.org`; also added as an `ExtraIndexUrls` entry. |
| `--out FILE` | stdout | Write the JSON block to a file instead of printing it. |
| `--update PLUGIN.UPLUGIN` | — | Patch the `PythonRequirements` field of this `.uplugin` file in place. |

## Notes

- Only the standard library is used — no `pip`, `requests`, or `setuptools` needed to run it.
- Every hash is SHA-256, matching what `pip install --require-hashes` expects.
- If a package has no stable release, the newest pre-release is used as a fallback.

## License

[MIT](./LICENSE) © Nick Schipano
