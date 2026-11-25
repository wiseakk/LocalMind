"""Hand a checked, read-only file descriptor to the desktop session."""


def open_document(descriptor):
    from .file_access import FileAccessError
    try:
        from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage, QDBusUnixFileDescriptor
    except ImportError as exc:
        raise FileAccessError('Для открытия в Linux нужен модуль Qt D-Bus.') from exc

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        raise FileAccessError('Шина D-Bus рабочего стола недоступна.')
    request = QDBusMessage.createMethodCall('org.freedesktop.portal.Desktop',
        '/org/freedesktop/portal/desktop', 'org.freedesktop.portal.OpenURI', 'OpenFile')
    request.setArguments(['', QDBusUnixFileDescriptor(descriptor), {'ask': True}])
    reply = bus.call(request, QDBus.CallMode.Block, 3000)
    if reply.type() != QDBusMessage.MessageType.ReplyMessage or not reply.arguments():
        raise FileAccessError('Портал рабочего стола не принял открытие. Проверь xdg-desktop-portal и обработчик документов.')
