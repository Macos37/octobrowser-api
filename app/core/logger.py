import logging
import os

from app.resources.project import ROOT_DIR


class EmojiFormatter(logging.Formatter):
    """Кастомный форматтер логов с эмодзи для разных уровней логирования."""

    EMOJI_MAP = {
        'DEBUG': '🔍',
        'INFO': '✅',
        'WARNING': '⚠️',
        'ERROR': '❌',
        'CRITICAL': '🔥'
    }

    def format(self, record):
        emoji = self.EMOJI_MAP.get(record.levelname, '📝')
        record.emoji = emoji
        return super().format(record)


logger = logging.getLogger('root_logger')

handler = logging.StreamHandler()
formatter = EmojiFormatter(
    '%(emoji)s [%(levelname)s] {%(module)s:%(lineno)d} %(asctime)s %(message)s'
)
handler.setFormatter(formatter)

file_handler = logging.FileHandler(os.path.join(ROOT_DIR, 'log.txt'))
file_formatter = EmojiFormatter(
    '%(emoji)s [%(levelname)s] {%(module)s:%(lineno)d} %(asctime)s %(message)s'
)
file_handler.setFormatter(file_formatter)
file_handler.setLevel(logging.ERROR)

logger.addHandler(handler)
logger.addHandler(file_handler)
logger.setLevel(logging.DEBUG)
logger.propagate = False
