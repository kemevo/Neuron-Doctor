# Using Neuron Doctor from an AI agent

Neuron Doctor ships a read-only [MCP](https://modelcontextprotocol.io) server.
It answers from the collector's database, through the same engine as the CLI,
and never calls the chain, a wallet or the network itself.

```bash
pip install -e ".[mcp]"
neuron-doctor mcp --db data/neuron-doctor.sqlite
```

Claude Code:

```bash
claude mcp add neuron-doctor -- neuron-doctor mcp --db /path/to/neuron-doctor.sqlite
```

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
