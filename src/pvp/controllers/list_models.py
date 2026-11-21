"""List models for QML: rows are plain dicts, one role per key."""
from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Qt, Property, Signal


class RowListModel(QAbstractListModel):
    """`roles` names the keys of a row (avoid QML names like "id"/"index").
    set_rows() resets the model only when rows were added, removed or
    reordered (by `key`); otherwise it emits dataChanged for the rows that
    differ, so delegates — and their hover/focus state — survive."""

    countChanged = Signal()

    def __init__(self, roles: list[str], key: str, parent=None):
        super().__init__(parent)
        self.__roles = list(roles)
        self.__key = key
        self.__rows: list[dict] = []

    def roleNames(self):
        return {Qt.UserRole + i: QByteArray(name.encode()) for i, name in enumerate(self.__roles)}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.__rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.__rows):
            return None
        i = role - Qt.UserRole
        if not 0 <= i < len(self.__roles):
            return None
        return self.__rows[index.row()].get(self.__roles[i])

    @Property(int, notify=countChanged)
    def count(self) -> int:
        return len(self.__rows)

    def rows(self) -> list[dict]:
        return list(self.__rows)

    def set_rows(self, rows: list[dict]):
        rows = [dict(r) for r in rows]
        if [r[self.__key] for r in rows] != [r[self.__key] for r in self.__rows]:
            old_count = len(self.__rows)
            self.beginResetModel()
            self.__rows = rows
            self.endResetModel()
            if len(rows) != old_count:
                self.countChanged.emit()
            return
        for i, (old, new) in enumerate(zip(self.__rows, rows)):
            if old != new:
                self.__rows[i] = new
                idx = self.index(i)
                self.dataChanged.emit(idx, idx)
