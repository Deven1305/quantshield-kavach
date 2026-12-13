"""The FastAPI proxy that speaks Delta's REST API and decides every order with Cedar.

Only Cedar is in the order path: this package must not import a model, a network LLM client or kavach.watch.
"""
