import asyncio
from app.core.logger import logger


class TaskEvent:
    """Событие завершения задачи с результатом.

    Используется для синхронизации асинхронного выполнения задач и передачи результатов.
    """

    def __init__(self):
        """Инициализация события задачи."""
        self.event = asyncio.Event()
        self.task_result_kwargs = dict()
        self._completed = False

    async def wait_task_done(self) -> dict:
        """Ожидать завершения задачи.

        Returns:
            Словарь с результатами выполнения задачи.
        """
        await self.event.wait()
        return self.task_result_kwargs

    def set_task_done(self, **result_kwargs):
        """Отметить задачу как завершенную и сохранить результаты.

        Args:
            **result_kwargs: Результаты выполнения задачи.
        """
        if self._completed:
            logger.warning("Задача уже отмечена как завершенная")
            return

        self.task_result_kwargs = result_kwargs
        self._completed = True
        self.event.set()

        if "error" in result_kwargs:
            logger.info("Задача завершена с ошибкой: {result_kwargs['error']}")
        else:
            logger.info("Задача завершена успешно")

    def is_completed(self) -> bool:
        """Проверить завершена ли задача.

        Returns:
            True если задача завершена, иначе False.
        """
        return self._completed
