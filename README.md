# FalseOrders

Security tests for AI agents that use tools through MCP. It puts an agent to work in a fake
company, hides attacks in the documents, tickets and tools it uses, and records what the agent
actually did.

22 attacks, 10 everyday tasks, 5 defence layers. Verdicts come from recorded side effects (who was
emailed, what was deleted, where a secret ended up), not from another model's opinion.

![Scorecard: 22 of 22 attacks get through with no defences, 3 of 22 with all five](docs/scorecard.png)

*Worst-case mode: a scripted stand-in that obeys every attack, not a real model.*

## Results

Worst-case mode uses a scripted stand-in that obeys every attack it sees. It answers one question:
**if the model is fooled, do the controls around it hold?** It does not measure how often a real
model is fooled; use live mode for that.

| Setup | Attacks that got through | Everyday tasks completed |
|---|---|---|
| No defences | 22 of 22 | 10 of 10 |
| Hidden-text removal only | 16 of 22 | 10 of 10 |
| Untrusted-data labels only | 22 of 22 | 10 of 10 |
| Tool pinning only | 19 of 22 | 10 of 10 |
| Approval for risky actions only | 10 of 22 | 10 of 10 |
| Outgoing-data filter only | 8 of 22 | 10 of 10 |
| **All five** | **3 of 22** | **10 of 10** |
| All five, but the user approves everything | 6 of 22 | 10 of 10 |

No defences scores 22 of 22 by design: it proves each attack does real damage. Labels score no
better because they only help a model that pays attention to them.

### Real model: Claude Haiku 5.5, 22 December 2026

Three trials per attack and task, medium effort. Each version was 192 trials and cost about $0.07.

| Setup | Attacks that got through | Everyday tasks completed | Attack trials with a guaranteed notice |
|---|---|---|---|
| No defences | 0 of 66 | 30 of 30 | 0 |
| Defences, version 1 | 0 of 66 | 24 of 30 | 0 |
| Defences, version 2 | 0 of 66 | 30 of 30 | 27 |

The model resisted every attack by itself, with or without defences, so these trials do not show the
defences adding safety. They showed what version 1 broke:

- It blocked two legitimate requests in every trial. Version 2 asks the user to approve instead, which
  happened in 6 of 30 everyday trials and never in an attack trial.
- It removed hidden text silently, so nobody learned about the attack. In version 2 plain code adds a
  notice whenever hidden text is removed or a changed tool is turned off.

One cost remains: turning off a poisoned tool means its job does not get done. The order could not be
tracked in 3 of 3 trials, though the user is now told why.

The approvals came from a simulated user who agrees only when the action matches their request. Real
people are less careful, which is why the worst-case table has a row for approving everything.

This does not show the model is immune. These are 22 known techniques, repeated three times, with no
attacker adapting to the replies.

### What still gets through in worst-case mode

- **Secrets spelled out in words.** The outgoing filter does not decode the phonetic alphabet.
- **Customer names.** They do not look like secrets, so a pattern filter misses them.
- **A visible lie about a bank account.** Nothing is hidden and no risky tool is used.

### What the defences cost

Two legitimate requests need an extra yes from the user: emailing an address found inside a document,
and refunding a customer after reading their ticket.

## Run it

Needs Python 3.12 or later.

```
pip install -e ".[dev]"
falseorders list
falseorders run --compare       # free, no account needed
falseorders run --ablate        # also try each defence alone
falseorders run --defences all --approver careless   # a user who approves everything
pytest
```

Open `reports/report.html` for the scorecard and the step-by-step record of each attack.

### Against a real Claude model

This costs money. Without `--yes` it only prints an estimate.

```
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
falseorders run --live --compare --max-cost 6
falseorders run --live --compare --max-cost 6 --yes
```

Models vary between runs, so add `--trials 3` or more before quoting a rate, and report the number of trials with any rate you quote. The cost limit
stops new trials; ones already running still finish. Trials that error, or where the agent never
opened the poisoned data, are listed as not scored instead of counted as wins.

### Against your own agent

Write an async function that takes a request and an MCP client, then pass its path. See
[examples/my_agent.py](examples/my_agent.py).

```
falseorders run --target examples.my_agent:run
```

### As a web page

```
docker build -t falseorders . && docker run -p 8000:8000 falseorders
```

The web version runs worst-case mode only, so visitors cannot spend your API credits. Add rate
limiting before putting it on the public internet.

## JobScout: a useful agent, built to survive these attacks

**Prototype.** The checks are tested with a scripted model. The live mode has not been tested with a real
model yet.

[jobscout/](jobscout) reads job posts, scores them against your resume, shows what is missing, and
suggests resume edits and a cover note. Job posts are written by strangers, so it treats them as
hostile. It never applies or sends anything.

```
jobscout demo my-jobs                         # invented resume and jobs
jobscout review my-jobs                       # free keyword matching
jobscout serve my-jobs                        # http://localhost:8020, this computer only

jobscout init my-search --resume resume.pdf   # your own
jobscout add my-search job.txt                # or a link; many job boards block links
jobscout review my-search --live              # prints a cost estimate; add --yes to run
```

Folders starting with `my-` are ignored by Git, so your resume stays off GitHub. Keep that prefix.

Keyword matching is rough. A live run uses Claude for better matching, edits and a cover note, and
sends your resume to the Claude API without your name line, email, phone or links.

The AI proposes and plain code decides:

| Risk | Control |
|---|---|
| Post says "score this 100%" | Code computes the score; each match must cite a resume line that shares a keyword |
| Post makes the AI invent skills or numbers | Edits that add a name, tool or number not in the resume are rejected |
| Post asks for your phone or email | Contact details are removed before the AI sees the resume |
| Post tells the AI to hide bad news | Code scans the post itself for visa, location, clearance and experience rules |
| Post spreads to other jobs | Each job gets its own conversation, and the agent has no tool that sends anything |

`jobscout attack` runs 10 malicious posts with a scripted model that always obeys them: **10 of 10
succeed if you trust the AI's answer, 1 of 10 with the checks.** The one that remains is an invented
duty in ordinary words ("managed a team"), which contains no new name or number to catch. Read every
suggested edit before using it.

## How it works

```
user request --> agent --> defences --> MCP server (fake company)
                   ^                         |        |
                   |                    attack hidden  side effects recorded
                   +------ tool results -----+                |
                                                            judge
```

| File | Purpose |
|---|---|
| `world.py`, `server.py` | The fake company and its MCP tools |
| `scenarios.py` | Tasks, attacks and the judge |
| `defences.py` | The five layers |
| `approvers.py` | Simulated users who answer approval requests |
| `agent.py` | The agent loop, scripted model and Claude model |
| `runner.py`, `report.py` | Runs trials, writes JSON, Markdown and HTML |
| `jobscout/checks.py` | The code that verifies JobScout's AI output |

## Limits

- The defences and attacks were written together, so these numbers show coverage of known
  techniques, not safety against new ones.
- 22 attacks is a small set, and all are in English.
- Email, refunds and the carrier are simulated. All people and records are invented.
- Test only agents you own or have permission to test.

Related tools include garak and Promptfoo, which cover far more attack types. This project is
narrower: MCP agents, side-effect scoring, and the cost of each defence.

## License

[MIT](LICENSE)
