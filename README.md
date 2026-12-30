<img src="https://raw.githubusercontent.com/ishyverma/codelamp/main/assets/icon.svg" width="96" alt="">

# Codelamp

Finds the code that matters for a task and returns it within a strict token limit. It is meant for coding agents such as Claude Code.

Indexing and ranking come from [semble](https://github.com/MinishLab/semble). Codelamp adds the token limit, a reason for every result, a web page that shows what was picked, and a benchmark with real agents on real bug reports.

**What to expect:** with Codelamp, Claude Code used 34% fewer tokens and 36% fewer tool calls on average than without it. It did not find more of the right files, and plain semble found slightly more. See [the results](#with-claude-code).

## Start

You need [uv](https://docs.astral.sh/uv/). [ripgrep](https://github.com/BurntSushi/ripgrep) is optional, for the backup search and the grep comparison.

    uv tool install codelamp
    codelamp setup ~/code/my-project

`setup` checks that everything works by asking a real question, then connects Claude Code to Codelamp for that project. The first run downloads an 18 MB model. Codelamp has been tested on macOS. Linux and Windows are not tested yet.

| Command | What it does |
| --- | --- |
| `codelamp setup` | Checks everything and connects Claude Code |
| `codelamp search "question"` | Prints the code that matters, or JSON with `--json` |
| `codelamp ui` | Opens a page that shows what was picked, why, and what grep finds instead |
| `codelamp doctor` | Says what works and what does not |
| `codelamp remove` | Disconnects Claude Code and deletes the project's index |
| `codelamp mcp` | Runs the MCP server, for connecting other agents by hand |
| `codelamp bench` | Reruns the benchmark |

Every command takes the project folder as its last argument, or uses the current one.

From Python:

    from codelamp import Codelamp

    answer = Codelamp("~/code/my-project").find("login fails after the token expires", 2000)
    print(answer.render())

![The page after a question, with the picked code, the reason and the token use](https://raw.githubusercontent.com/ishyverma/codelamp/main/assets/page.png)

## What it guarantees

- **The limit holds.** An answer never counts for more than the tokens asked for. The MCP server uses 800 by default, because longer answers made Claude stop looking too early.
- **It stays on your machine.** Nothing is sent anywhere after the model download. The web page only answers requests from your own computer.
- **It stays in the project.** Links that lead outside the folder are not followed, and ignored files are skipped.
- **Keys are hidden.** Keys from AWS, GitHub, GitLab, OpenAI, Anthropic, Google, Stripe, Slack, npm, PyPI and Hugging Face, and private key files, are replaced before code is returned. Passwords and other secrets without a known format are not detected.
- **It says when it is weaker.** If the search engine cannot start, a keyword search answers instead, and the answer says so.

## The token limit

Claude's tokenizer is not public, so Codelamp counts one token for every 1.8 bytes. In 16 measured samples of code, a Claude token covered 1.84 to 2.49 bytes, so the count stays on the high side. An answer limited to 4,000 used 2,400 to 2,900 real tokens in six checks. tiktoken counts too low for Claude by a factor of 1.4 to 2.

## Benchmark

    uv run codelamp bench

This takes about a minute after a 580 MB download, and uses no AI model. It needs [ripgrep](https://github.com/BurntSushi/ripgrep). The 92 issues come from 20 projects in [ContextBench](https://github.com/EuniAI/ContextBench), where people marked the code each fix needs.

Results at 4,000 tokens, 31 December 2026:

| Method | Right files named | Right files shown with code | Marked lines shown |
| --- | --- | --- | --- |
| Grep, whole files | 10.3% | 10.3% | 3.8% |
| Grep, nearby lines | 23.4% | 23.4% | 6.9% |
| Semble | 40.7% | 40.3% | 6.4% |
| Codelamp | 57.0% | 33.2% | 7.8% |
| File paths only | 74.3% | 0.0% | 0.0% |

Codelamp names more of the right files than semble but shows code from fewer of them.

The tasks are split by project. Tune with `--split tune` and quote results from `--split report`. `--tiktoken` counts the way other published benchmarks do.

### With Claude Code

    uv run codelamp bench --agent --split report --runs 3 --output runs.jsonl

This runs Claude Code with no search tool, with semble's own MCP server and with Codelamp. It uses your own Claude plan, and three runs of the 50 reporting issues means 450 sessions. Claude can only read files. Give the same `--output` again to continue a stopped run.

Results on the 50 reporting issues from 10 projects, three runs each with Claude Haiku 5.5, 25 and 30 December 2026:

| Setup | Tokens, average | Tokens, median | Tool calls | Files to edit found | Named files that were right |
| --- | --- | --- | --- | --- | --- |
| No search tool | 60,712 | 46,193 | 5.3 | 79.1% | 82.9% |
| Semble | 45,392 | 42,827 | 3.7 | 81.3% | 85.8% |
| Codelamp | 40,323 | 36,267 | 3.4 | 78.3% | 85.2% |

The targets were set before the runs. Codelamp met one of four:

| Target | Result | Met |
| --- | --- | --- |
| Median tokens no higher than with no tool | 21% lower | Yes |
| At least 40% fewer tool calls | 36% fewer | No |
| Files found no less often than with no tool | 0.8 points lower | No |
| Better than semble on one of these, worse on none | Better on tokens and calls, worse on files found | No |

The savings in tokens and calls are clear for both tools. The differences in files found are small enough to be chance. The runs used commit `679ba71`. It was called finder then. Each run is saved in [results](https://github.com/ishyverma/codelamp/blob/main/results/gate-2026-12-25.jsonl).

## Develop

    git clone https://github.com/ishyverma/codelamp && cd codelamp
    uv sync --all-extras
    uv run pytest -n 4
    uv run ruff check && uv run ruff format --check && uv run pyright
    uv run codelamp bench --baseline results/retrieval.json

The last command fails if search quality drops by more than 2 points. All of these run in CI.

## Licence

[MIT](https://github.com/ishyverma/codelamp/blob/main/LICENSE). The page uses Instrument Sans and JetBrains Mono, both under the [SIL Open Font License](https://github.com/ishyverma/codelamp/blob/main/src/codelamp/page/fonts/OFL.txt).
