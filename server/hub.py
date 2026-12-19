"""Pushes live events to the browsers of one account."""
import asyncio
from collections import defaultdict


class Hub:
    def __init__(self):
        self.queues = defaultdict(set)

    def join(self, user_id):
        q = asyncio.Queue(maxsize=2000)
        self.queues[user_id].add(q)
        return q

    def leave(self, user_id, q):
        self.queues[user_id].discard(q)

    def send(self, user_id, event):
        for q in list(self.queues[user_id]):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # A browser this far behind reloads everything when it reconnects.
                self.leave(user_id, q)
                while not q.empty():
                    q.get_nowait()
                q.put_nowait(None)

    def users(self):
        return [u for u, qs in self.queues.items() if qs]


hub = Hub()
