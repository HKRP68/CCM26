"""Stats HQ: the read-only cricket data behind the dedicated stats bot.

``book``     one tournament's figures, worked out once and cached
``views``    the JSON each Mini App screen asks for
``records``  figures that span several tournaments
``club``     a team as its owner sees it: progress, dressing room, what is next
``owner_news`` the private messages to owners, and who wants them
``ready_news`` those before a match: who is Match Ready and what is missing
``media``    logos, portraits, cards and scorecard pictures
``web``      the Flask application that serves all of it

Apart from notes on what was sent and who wants messages, nothing here writes, and no user id, chat id or hidden captain's
choice leaves it.
"""
