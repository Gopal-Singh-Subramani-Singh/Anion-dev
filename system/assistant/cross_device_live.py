

class CrossDeviceLiveLoop:
    def __init__(self):
        self.is_running = False

    def start(self):
        self.is_running = True

    def stop(self):
        self.is_running = False

    def heartbeat(self):
        pass

    def record_local_activity(self, context: dict):
        pass

    def pull_remote_activity(self):
        pass

    def detect_resume_opportunity(self, context: dict) -> dict | None:
        return {
            "type": "resume_device",
            "label": "Resume from laptop",
            "source": ["Device"]
        }

    def detect_conflict(self, thread_id: str) -> dict | None:
        return None
