# finder

Finds the code that matters for a task and returns it within a strict token limit. It is meant for coding agents such as Claude Code and Cursor. The name is a placeholder.

Indexing and ranking come from [semble](https://github.com/MinishLab/semble). finder adds the token limit, a reason for every result, and a benchmark on real issues.

Status: milestone 1 of the [PRD](https://claude.ai/artifact/Rdhn5NwamZEBGDiZDf3gwu). There is a command line and a Python library. The MCP server and web page come later.

## Use it

    uv sync --all-extras
    uv run finder search "login fails after the token expires" ~/code/my-project --max-tokens 2000

The first search downloads an 18 MB model and builds an index. Later searches re-read only the files that changed. Add `--json` for scripts.

From Python:

    from finder import Finder

    answer = Finder("~/code/my-project").find("login fails after the token expires", 2000)
    print(answer.render())

## The token limit

Claude's tokenizer is not public, so finder counts one token for every 1.8 bytes. In 16 measured samples of code, a Claude token covered 1.84 to 2.49 bytes, so the count stays on the high side. An answer limited to 4,000 used 2,400 to 2,900 real tokens in six checks. tiktoken counts too low for Claude by a factor of 1.4 to 2.

## Benchmark

    uv run finder bench

This takes about a minute after a 580 MB download, and uses no AI model. It needs [ripgrep](https://github.com/BurntSushi/ripgrep). The 92 issues come from 20 projects in [ContextBench](https://github.com/EuniAI/ContextBench), where people marked the code each fix needs.

Results at 4,000 tokens, 25 December 2026:

| Method | Right files named | Right files shown with code | Marked lines shown |
| --- | --- | --- | --- |
| Grep, whole files | 10.3% | 10.3% | 3.8% |
| Grep, nearby lines | 23.4% | 23.4% | 6.9% |
| Semble | 40.7% | 40.3% | 6.4% |
| finder | 57.2% | 33.2% | 7.8% |
| File paths only | 74.3% | 0.0% | 0.0% |

finder names more of the right files than semble but shows code from fewer of them. In a first test with Claude Code, the two performed the same.

The tasks are split by project. Tune with `--split tune` and quote results from `--split report`. `--tiktoken` counts the way other published benchmarks do.

## Develop

    uv run pytest -n 4
    uv run ruff check && uv run ruff format --check && uv run pyright
