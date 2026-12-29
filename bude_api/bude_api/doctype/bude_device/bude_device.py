from frappe.model.document import Document

from bude_api.services.admin.notification_devices import revoke_registered_device


class BudeDevice(Document):
    """One signed-in app on one device. Its key stops working when disabled."""

    def on_update(self):
        if not self.enabled:
            self._stop_push()

    def on_trash(self):
        self._stop_push()

    def _stop_push(self):
        # A lost phone must not keep showing notifications.
        revoke_registered_device(self.user, self.device_id)
