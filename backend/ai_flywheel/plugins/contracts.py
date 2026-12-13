"""The thin boundary between the kernel and the plugins.

Two plugins sit beside the kernel: ``wiki_schema`` (the contract a mounted Wiki imposes on
what may be written) and ``feishu`` (the Feishu approval channel and its ``lark-cli``
invocation layer). The kernel imports a concrete plugin only where it assembles one —
``runtime.py``, the knowledge / delivery / runner adapters and the pipeline — and
``tests/test_arch_invariants.py`` fails when any other kernel module does. Whatever the
rest of the kernel needs from a plugin it takes from here.

So this module is a leaf: it imports nothing from a plugin and nothing from the kernel.
A plugin may import it; it must never import a plugin back. The interactive-approval
protocol itself is not duplicated here: it stays in ``core/approval_channel.py``.
"""
from __future__ import annotations

#: The concrete plugins that ship beside the kernel, by package name under ``plugins/``.
PLUGIN_NAMES: tuple[str, ...] = ("wiki_schema", "feishu")

# The schema contract of a mounted Wiki: never read back through the document surface.
SCHEMA_FILE_NAME = ".wiki-schema.md"


class PluginCliUnavailableError(RuntimeError):
    """A plugin's external command-line tool cannot be resolved to an invocation it may run.

    A plugin raises its own subclass; the kernel catches this base and never names the
    plugin's class.
    """
