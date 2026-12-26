from collections import deque
import time
from pythonosc.udp_client import SimpleUDPClient

def split_chat(text, limit=144):
    text = " ".join(text.split())
    chunks, current, length = [], "", 0
    for char in text:
        units = len(char.encode("utf-16-le")) // 2
        if length + units > limit:
            chunks.append(current); current = ""; length = 0
        current += char; length += units
    if current: chunks.append(current)
    return chunks


class VRChatOSC:
    def __init__(self, host: str, port: int):
        self.client = SimpleUDPClient(host, port)
        self.pending = deque()
        self.last_send = 0.0

    def send_chatbox(self, text: str) -> bool:
        chunks = split_chat(text)
        # Atomic groups: no silent eviction of one language or part of a sentence.
        if len(self.pending) + len(chunks) > 12: return False
        self.pending.extend(chunks)
        return True

    def tick(self):
        if self.pending and time.monotonic() - self.last_send >= 2.0:
            self.client.send_message("/chatbox/input", [self.pending.popleft(), True, False])
            self.last_send = time.monotonic()

    def clear(self):
        self.pending.clear()

    def close(self):
        self.clear()
        self.client._sock.close()

