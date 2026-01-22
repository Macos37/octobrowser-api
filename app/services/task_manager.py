from app.services.task_event import TaskEvent
from app.core.logger import logger
import uuid


class TaskManager:
    """Менеджер для управления асинхронными задачами скрейпинга.

    Хранит и управляет жизненным циклом задач, предоставляет интерфейс для ожидания результатов.
    """

    def __init__(self):
        """Инициализация менеджера задач."""
        self.task_storage: dict[uuid.UUID, TaskEvent] = dict()

    def add_task(self, task_uuid: uuid.UUID):
        """Добавить новую задачу в хранилище.

        Args:
            task_uuid: Уникальный идентификатор задачи.
        """
        self.task_storage[task_uuid] = TaskEvent()

    def set_task_done(self, task_uuid: uuid.UUID, **result_kwargs):
        """Отметить задачу как завершенную с результатами.

        Args:
            task_uuid: Идентификатор задачи.
            **result_kwargs: Результаты выполнения задачи.
        """
        if task_uuid in self.task_storage:
            self.task_storage[task_uuid].set_task_done(**result_kwargs)
        else:
            logger.warning(f"Задача {task_uuid} не найдена в хранилище")

    def set_all_task_done(self):
        """Отметить все задачи как неуспешные.

        Используется при аварийной остановке сервиса.
        """
        logger.info(
            f"Отметка всех {len(self.task_storage)} задач как неуспешных")
        for task in list(self.task_storage.values()):
            task.set_task_done(**{'error': 'request failed'})

    def clear(self):
        """Очистить все задачи из хранилища."""
        count = len(self.task_storage)
        self.task_storage.clear()
        logger.info(
            f"Очищено {count} задач из хранилища")

    async def get_task_result(self, task_uuid: uuid.UUID) -> dict:
        """Получить результат выполнения задачи.

        Ожидает завершения задачи и удаляет ее из хранилища.

        Args:
            task_uuid: Идентификатор задачи.

        Returns:
            Словарь с результатами выполнения задачи.

        Raises:
            ValueError: Если задача не найдена.
        """
        if task_uuid not in self.task_storage:
            raise ValueError(f"Task {task_uuid} not found")

        task_event = self.task_storage.get(task_uuid)
        if not task_event:
            raise ValueError(f"Task {task_uuid} was removed")

        try:
            result = await task_event.wait_task_done()
            return result
        finally:
            self.task_storage.pop(task_uuid, None)

    def get_active_tasks_count(self) -> int:
        """Получить количество активных задач.

        Returns:
            Количество задач в хранилище.
        """
        return len(self.task_storage)
