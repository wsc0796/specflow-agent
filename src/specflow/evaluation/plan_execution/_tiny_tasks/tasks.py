"""用户自有 JSON 任务存储固定样本；不为验收器重写业务语义。"""

import json
from pathlib import Path
from uuid import uuid4


class TaskStore:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else []

    def save(self, tasks):
        self.path.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")

    def add(self, title):
        title = title.strip()
        if not title:
            raise ValueError("Title is required")
        tasks = self.load()
        task = {"id": uuid4().hex[:12], "title": title, "completed": False}
        tasks.append(task)
        self.save(tasks)
        return task

    def complete(self, identifier):
        tasks = self.load()
        for task in tasks:
            if task["id"] == identifier:
                task["completed"] = True
                self.save(tasks)
                return task
        raise KeyError(identifier)

    def list(self, status="all"):
        if status not in {"all", "open", "done"}:
            raise ValueError("Unknown status")
        return [
            task
            for task in self.load()
            if status == "all" or task["completed"] == (status == "done")
        ]
