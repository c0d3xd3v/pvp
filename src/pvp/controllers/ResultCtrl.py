import re
from PySide6.QtCore import Property, QObject, Signal, Slot


def _natural_sort_key(s):
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', s)]


class ResultCtrl(QObject):
    functionNamesChanged = Signal()
    currentFieldChanged = Signal()

    def __init__(self, scene_ctrl):
        super().__init__()
        self.__result_data = None
        self.__scene_ctrl = scene_ctrl
        self.__current_field_name = None

    def load_result(self, data):
        self.__result_data = data
        self.__current_field_name = None
        self.functionNamesChanged.emit()
        self.currentFieldChanged.emit()

    def clear(self):
        if self.__result_data is None:
            return
        self.__result_data = None
        self.__current_field_name = None
        self.functionNamesChanged.emit()
        self.currentFieldChanged.emit()

    @Property('QVariantList', notify=functionNamesChanged)
    def functionNames(self) -> list:
        if self.__result_data is None:
            return []
        return sorted(self.__result_data.fields, key=_natural_sort_key)

    @Property(bool, notify=currentFieldChanged)
    def currentFieldVectorValued(self) -> bool:
        if self.__result_data is None or self.__current_field_name is None:
            return False
        data = self.__result_data.fields.get(self.__current_field_name)
        if data is None:
            return False
        return data.ndim > 1 and data.shape[1] > 1

    @Slot(str)
    def selectFunctionByName(self, name):
        if self.__result_data is None or name not in self.__result_data.fields:
            return
        self.__current_field_name = name
        self.__scene_ctrl.select_function(name)
        self.currentFieldChanged.emit()

    @Slot(bool, float)
    def apply_vector_field_on_position(self, should_apply, scale):
        self.__scene_ctrl.apply_vector_field_on_position(should_apply, scale)

    @Slot(float)
    def setAnimationTime(self, t):
        self.__scene_ctrl.set_animation_time(t)
