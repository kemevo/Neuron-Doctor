# Using Neuron Doctor from an AI agent

Neuron Doctor ships a read-only [MCP](https://modelcontextprotocol.io) server.
It answers from the collector's database through the same engine as the CLI,
or, with no database on the machine, from the public site's API. It never
calls the chain or touches a wallet.

From the live site, nothing to set up (Claude Code):

```bash
claude mcp add neuron-doctor -- uvx --from \
  "neuron-doctor[mcp] @ git+https://github.com/kemevo/Neuron-Doctor" neuron-doctor mcp
```

From your own collector's database:

```bash
pip install -e ".[mcp]"
claude mcp add neuron-doctor -- neuron-doctor mcp --db /path/to/neuron-doctor.sqlite
```

`--api https://your-host` uses another Neuron Doctor instance. In site mode the
X-Ray covers the last day and the timeline the last week, whatever the tool
call asks.

Any MCP client that starts a stdio server works the same way. The tools are
listed in [skills/neuron-doctor/SKILL.md](../skills/neuron-doctor/SKILL.md),
which can also be installed as an agent skill so the agent knows how to
answer: lead with the action, quote evidence, say how old the data is.

To try it without a collector, point it at the demo dataset after
decompressing it:

```bash
gunzip -k sn102-eviction.sqlite.gz
neuron-doctor mcp --db sn102-eviction.sqlite
```
