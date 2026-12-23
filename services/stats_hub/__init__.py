"""Stats HQ: the read-only cricket data behind the dedicated stats bot.

``book``     one tournament's figures, worked out once and cached
``views``    the JSON each Mini App screen asks for
``records``  figures that span several tournaments
``media``    logos, portraits, cards and scorecard pictures
``web``      the Flask application that serves all of it

Nothing in this package commits, and no user id, chat id or hidden captain's
choice leaves it.
"""
