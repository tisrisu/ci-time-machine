"""How long does a model take to write a test, and how many tokens? Three practice bugs.

    uv run python scripts/try_model.py http://127.0.0.1:8080/v1

The address is any server with the usual chat completions API. The answers are printed, never
run. The three functions must not be among the bugs that are scored later.
"""

import ast
import json
import sys
import time
import urllib.request
from pathlib import Path

from ctm.config import load_config
from ctm.history import ensure_clone, git

PRACTICE = (
    (
        "click",
        "333c28d79cd982990ee98eef61ec20ab1a4f38ba",
        "src/click/termui.py",
        126,
        '    if isinstance(default, (io.IOBase, _LazyFile)) or hasattr(default, "name"):',
    ),
    (
        "more-itertools",
        "32dc4272e5661d4d17286553ef14125bc29e5923",
        "more_itertools/more.py",
        5112,
        "    return first_true(count(odd, step=3), pred=is_prime)",
    ),
    (
        "networkx",
        "d24712d98cf15a0e3b29c217112f9412466803b0",
        "networkx/algorithms/bipartite/community.py",
        599,
        "                drop_edges = [k for k in inter if drop_label not in k]",
    ),
)

PROMPT = """This function is in `{file}`:

```python
{function}
```

A bug could slip in unnoticed. If this line

```python
{before}
```

became

```python
{after}
```

no existing test would fail. Write one pytest test that passes on the function as it is and fails
with the bug. Use the public interface of the package. Answer with one Python code block that
holds the imports and the test function, and nothing else.
"""


def outer_function(source: str, line: int) -> str:
    for node in ast.parse(source).body:
        inside = [node, *(node.body if isinstance(node, ast.ClassDef) else [])]
        for item in inside:
            if isinstance(item, ast.FunctionDef) and item.end_lineno is not None:
                first = min([item.lineno, *(d.lineno for d in item.decorator_list)])
                if first <= line <= item.end_lineno:
                    return "\n".join(source.splitlines()[first - 1 : item.end_lineno])
    raise ValueError(f"no function at line {line}")


def main(address: str) -> None:
    for repo, sha, file, line, after in PRACTICE:
        clone = ensure_clone(load_config(repo).url, Path(".work").resolve() / "clones" / repo)
        source = git(clone, "show", f"{sha}:{file}")
        prompt = PROMPT.format(
            file=file,
            function=outer_function(source, line),
            before=source.splitlines()[line - 1].strip(),
            after=after.strip(),
        )
        body = {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": 1500,
        }
        request = urllib.request.Request(
            f"{address}/chat/completions",
            json.dumps(body).encode(),
            {"Content-Type": "application/json"},
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(request, timeout=1800) as reply:
            answer = json.load(reply)
        seconds = time.perf_counter() - t0
        used = answer["usage"]
        print(
            f"## {repo} {file}:{line}: {used['prompt_tokens']} tokens in,"
            f" {used['completion_tokens']} out, {seconds:.0f} s,"
            f" stopped by {answer['choices'][0]['finish_reason']}\n"
        )
        print(answer["choices"][0]["message"]["content"], flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
