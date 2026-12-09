"""Where things live. Set AGENT_LEDGER_ROOT (default: current folder); path('agent_root', 'a', 'b') -> <root>/a/b."""
import os
def path(key, *parts):
    return os.path.join(os.environ.get('AGENT_LEDGER_ROOT') or os.getcwd(), *parts)
