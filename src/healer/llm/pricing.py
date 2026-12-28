from healer.llm.client import Usage
from healer.settings import AgentConfig


def cost_usd(usage: Usage, model: str, config: AgentConfig) -> float:
    """Cost of one call from the configured prices. An unpriced model is an error, because
    a silent zero would disable the budget."""
    price = config.prices_per_mtok[model]
    input_equivalent = (
        usage.input
        + usage.cache_read * config.cache_read_multiplier
        + usage.cache_write * config.cache_write_multiplier
    )
    return (input_equivalent * price.input + usage.output * price.output) / 1_000_000
