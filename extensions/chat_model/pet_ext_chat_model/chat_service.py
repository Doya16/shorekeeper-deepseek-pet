"""Runs 对话模型 requests (chat_model.complete / list_models) on a worker thread and hands the result back on the Qt thread.
One request at a time per service; a result that arrives after cancel() or after a newer start() is dropped."""
import itertools,threading
from PySide6.QtCore import QObject,Signal
from . import chat_model


class ChatService(QObject):
    finished=Signal(dict)   # dict(ticket, kind, ok, result | code + message, **extra)
    delivered=Signal(dict)  # internal: emitted on the worker thread, received on the Qt thread

    def __init__(self,parent=None):
        super().__init__(parent); self.tickets=itertools.count(1); self.current=0
        self.delivered.connect(self.on_delivered)

    @property
    def busy(self): return bool(self.current)

    def start(self,kind,work,**extra):
        """work() runs on a worker thread; returns the ticket. kind: 'reply', 'test' or 'models'."""
        ticket=next(self.tickets); self.current=ticket
        def run():
            try: result=dict(ok=True,result=work())
            except chat_model.ChatError as error: result=dict(ok=False,code=error.code,message=error.message)
            except Exception as error:  # a worker never dies silently
                result=dict(ok=False,code='internal',message=f'内部错误：{type(error).__name__}: {error}')
            try: self.delivered.emit(dict(result,ticket=ticket,kind=kind,**extra))
            except RuntimeError: pass  # the service was deleted while the request ran (the pet is closing)
        threading.Thread(target=run,daemon=True,name='chat-model-'+kind).start()
        return ticket

    def on_delivered(self,result):
        if result['ticket']!=self.current: return  # cancelled or replaced
        self.current=0; self.finished.emit(result)

    def cancel(self): self.current=0
