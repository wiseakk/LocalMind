"""Short-lived Qt D-Bus client for a single interactive portal request."""
import secrets

from PySide6.QtCore import QCoreApplication, QObject, QTimer, SLOT, Slot
from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage, QDBusObjectPath


SERVICE = 'org.freedesktop.portal.Desktop'
REQUEST = 'org.freedesktop.portal.Request'


def message(path, interface, method, args=()):
    call = QDBusMessage.createMethodCall(SERVICE, path, interface, method)
    call.setArguments(list(args))
    return call


def main():
    app = QCoreApplication([])
    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return 1
    sender = bus.baseService().removeprefix(':').replace('.', '_')
    token = 'localmind_' + secrets.token_hex(16)
    path = f'/org/freedesktop/portal/desktop/request/{sender}/{token}'

    class Receiver(QObject):
        @Slot('uint', 'QVariantMap')
        def response(self, code, values):
            uri = values.get('uri')
            if code == 0 and isinstance(uri, str) and uri.startswith('file://') and '\n' not in uri:
                print(uri, flush=True)
                app.exit(0)
            else:
                app.exit(2 if code == 1 else 1)

    receiver = Receiver()
    if not bus.connect(SERVICE, path, REQUEST, 'Response', receiver, SLOT('response(uint,QVariantMap)')):
        return 1

    def begin():
        reply = bus.call(message('/org/freedesktop/portal/desktop', 'org.freedesktop.portal.Screenshot', 'Screenshot',
                                 ['', {'interactive': True, 'modal': True, 'handle_token': token}]),
                         QDBus.CallMode.Block, 4000)
        if reply.errorName() in ('org.freedesktop.DBus.Error.AccessDenied', 'org.freedesktop.portal.Error.NotAllowed'):
            app.exit(4)
            return
        values = reply.arguments()
        if (reply.type() != QDBusMessage.MessageType.ReplyMessage or len(values) != 1
                or not isinstance(values[0], QDBusObjectPath) or values[0].path() != path):
            app.exit(1)

    def timeout():
        bus.asyncCall(message(path, REQUEST, 'Close'))
        app.exit(3)

    QTimer.singleShot(0, begin)
    QTimer.singleShot(44000, timeout)
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
