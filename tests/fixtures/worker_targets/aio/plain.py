"""Objects that connect at first use and stay connected. This module leaves the event loop alone."""

from __future__ import annotations

import asyncio
import socket


class Retriever:
    """Asks over a real connection. The other end is a socket in the same process."""

    server: socket.socket | None = None

    async def query(self, query: str) -> list[str]:
        if self.server is None:
            ours, self.server = socket.socketpair()
            self.reader, self.writer = await asyncio.open_connection(sock=ours)
        self.writer.write(query.encode() + b"\n")
        await self.writer.drain()
        self.server.sendall(self.server.recv(100))
        return [(await self.reader.readline()).decode().strip()]


class Embedder:
    """Puts work in a queue that a background task empties, as batching embedders do."""

    task: asyncio.Task[None] | None = None

    async def work(self) -> None:
        while True:
            text, answer = await self.queue.get()
            answer.set_result(text)

    async def query(self, query: str) -> list[str]:
        if self.task is None:
            self.queue: asyncio.Queue[tuple[str, asyncio.Future[str]]] = asyncio.Queue()
            self.task = asyncio.ensure_future(self.work())
        answer = asyncio.get_running_loop().create_future()
        await self.queue.put((query, answer))
        return [await answer]
