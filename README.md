# finder

Finds the code that matters for a task and returns it within a strict token limit. It is meant for coding agents such as Claude Code and Cursor. The name is a placeholder.

Indexing and ranking come from [semble](https://github.com/MinishLab/semble). finder adds the token limit, a reason for every result, and a benchmark on real issues.

Status: see the [PRD](https://claude.ai/artifact/Rdhn5NwamZEBGDiZDf3gwu). There is a command line, a web page, a Python library and an MCP server. In [the test with Claude Code](#with-claude-code), finder saved tokens and steps but did not beat semble on finding the right files.

## Use it

    uv sync --all-extras
    uv run finder search "login fails after the token expires" ~/code/my-project --max-tokens 2000

The first search downloads an 18 MB model and builds an index. Later searches re-read only the files that changed. Add `--json` for scripts.

See why code was picked, and what grep finds with the same limit:

    uv run finder ui ~/code/my-project

This opens a page that only your computer can reach. It shows the answer Claude would get, how the limit was spent, and what was left out.

From Python:

    from finder import Finder

    answer = Finder("~/code/my-project").find("login fails after the token expires", 2000)
    print(answer.render())

## Connect Claude Code

From the project you want to search:

    claude mcp add finder -- uv run --project /path/to/finder finder mcp .

The server has one tool, `find_code`. Its answers are limited to 800 tokens unless the agent asks for more. In tuning runs, longer answers made Claude stop looking too early and miss files.

## The token limit

Claude's tokenizer is not public, so finder counts one token for every 1.8 bytes. In 16 measured samples of code, a Claude token covered 1.84 to 2.49 bytes, so the count stays on the high side. An answer limited to 4,000 used 2,400 to 2,900 real tokens in six checks. tiktoken counts too low for Claude by a factor of 1.4 to 2.

## Benchmark

    uv run finder bench

This takes about a minute after a 580 MB download, and uses no AI model. It needs [ripgrep](https://github.com/BurntSushi/ripgrep). The 92 issues come from 20 projects in [ContextBench](https://github.com/EuniAI/ContextBench), where people marked the code each fix needs.

Results at 4,000 tokens, 31 December 2026:

| Method | Right files named | Right files shown with code | Marked lines shown |
| --- | --- | --- | --- |
| Grep, whole files | 10.3% | 10.3% | 3.8% |
| Grep, nearby lines | 23.4% | 23.4% | 6.9% |
| Semble | 40.7% | 40.3% | 6.4% |
| finder | 57.0% | 33.2% | 7.8% |
| File paths only | 74.3% | 0.0% | 0.0% |

finder names more of the right files than semble but shows code from fewer of them.

The tasks are split by project. Tune with `--split tune` and quote results from `--split report`. `--tiktoken` counts the way other published benchmarks do.

### With Claude Code

    uv run finder bench --agent --split report --runs 3 --output runs.jsonl

This runs Claude Code with no search tool, with semble's own MCP server and with finder. It uses your own Claude plan, and three runs of the 50 reporting issues means 450 sessions. Claude can only read files. Give the same `--output` again to continue a stopped run.

Results on the 50 reporting issues from 10 projects, three runs each with Claude Haiku 5.5, 25 and 30 December 2026:

| Setup | Tokens, average | Tokens, median | Tool calls | Files to edit found | Named files that were right |
| --- | --- | --- | --- | --- | --- |
| No search tool | 60,712 | 46,193 | 5.3 | 79.1% | 82.9% |
| Semble | 45,392 | 42,827 | 3.7 | 81.3% | 85.8% |
| finder | 40,323 | 36,267 | 3.4 | 78.3% | 85.2% |

The targets were set before the runs. finder met one of four:

| Target | Result | Met |
| --- | --- | --- |
| Median tokens no higher than with no tool | 21% lower | Yes |
| At least 40% fewer tool calls | 36% fewer | No |
| Files found no less often than with no tool | 0.8 points lower | No |
| Better than semble on one of these, worse on none | Better on tokens and calls, worse on files found | No |

The savings in tokens and calls are clear for both tools. The differences in files found are small enough to be chance. The runs used commit `fc5fd34`. Each one is saved in [results](results/gate-2026-12-25.jsonl).

## Develop

    uv run pytest -n 4
    uv run ruff check && uv run ruff format --check && uv run pyright
