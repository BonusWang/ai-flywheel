"""Plugins: optional capabilities the kernel assembles but never reaches into.

A plugin package implements one contract (``wiki_schema``: what a mounted Wiki allows to
be written; ``feishu``: the Feishu approval and notification channel). The kernel imports a
concrete plugin at its assembly points only; everything else goes through
:mod:`ai_flywheel.plugins.contracts`. This package init therefore imports nothing: importing
the contracts must never load a plugin.
"""
