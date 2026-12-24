"""Records SPY and TLT bid/ask quotes around the close, to measure what a trade at the close really costs.

Read-only: it only asks for quotes. It has no broker connection, places no orders of any kind, and shares nothing
with the frozen paper strategy in app.plain_paper (no files, tables or ledger).
"""
