/**
 * Frappe Desk – incoming call popup for Exotel.
 * Polls Notification Log every 4 s; shows a dismissible toast when
 * a new "Incoming Call from …" notification arrives for the current user.
 */
(function () {
  if (typeof frappe === 'undefined') return;

  // Frappe stores datetimes as "YYYY-MM-DD HH:MM:SS" in UTC.
  // new Date().toISOString() produces "YYYY-MM-DDTHH:MM:SS.mmmZ" which
  // sorts AFTER any same-day MySQL datetime due to the "T" character.
  function frappeNow() {
    return new Date().toISOString().replace('T', ' ').substring(0, 19);
  }
  var lastSeen = frappeNow();
  var POLL_MS = 4000;

  function showCallToast(subject) {
    var caller = subject.replace('Incoming Call from ', '').trim();

    // Remove any existing call toast
    var old = document.getElementById('exotel-call-toast');
    if (old) old.remove();

    var toast = document.createElement('div');
    toast.id = 'exotel-call-toast';
    toast.innerHTML =
      '<div style="' +
        'position:fixed;bottom:24px;right:24px;z-index:99999;' +
        'background:#fff;border-radius:12px;padding:16px 20px;' +
        'box-shadow:0 8px 32px rgba(0,0,0,0.18);' +
        'display:flex;align-items:center;gap:14px;min-width:260px;' +
        'border-left:4px solid #22c55e;font-family:inherit;' +
      '">' +
        '<div style="' +
          'width:40px;height:40px;border-radius:50%;' +
          'background:#dcfce7;display:flex;align-items:center;justify-content:center;flex-shrink:0;' +
        '">' +
          '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#22c55e" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">' +
            '<path d="M22 16.92v3a2 2 0 01-2.18 2 19.79 19.79 0 01-8.63-3.07A19.5 19.5 0 013.07 9.8 19.79 19.79 0 01.14 1.18 2 2 0 012.12 0h3a2 2 0 012 1.72 12.84 12.84 0 00.7 2.81 2 2 0 01-.45 2.11L6.09 7.91a16 16 0 006 6l1.27-1.27a2 2 0 012.11-.45 12.84 12.84 0 002.81.7A2 2 0 0122 14.92z"/>' +
          '</svg>' +
        '</div>' +
        '<div style="flex:1;">' +
          '<div style="font-weight:600;font-size:14px;color:#111;">Incoming Call</div>' +
          '<div style="font-size:13px;color:#555;margin-top:2px;">' + caller + '</div>' +
        '</div>' +
        '<button onclick="document.getElementById(\'exotel-call-toast\').remove()" style="' +
          'background:none;border:none;cursor:pointer;color:#999;font-size:18px;line-height:1;padding:0 2px;' +
        '">✕</button>' +
      '</div>';

    document.body.appendChild(toast);

    // Auto-dismiss after 30 seconds
    setTimeout(function () {
      var el = document.getElementById('exotel-call-toast');
      if (el) el.remove();
    }, 30000);
  }

  function poll() {
    var since = lastSeen;
    frappe.call({
      method: 'frappe.client.get_list',
      args: {
        doctype: 'Notification Log',
        filters: [
          ['for_user', '=', frappe.session.user],
          ['subject', 'like', 'Incoming Call from%'],
          ['creation', '>', since],
        ],
        fields: ['name', 'subject', 'creation'],
        order_by: 'creation desc',
        limit: 1,
      },
      callback: function (r) {
        if (r && r.message && r.message.length > 0) {
          var notif = r.message[0];
          lastSeen = notif.creation;
          showCallToast(notif.subject);
        }
      },
    });
  }

  // Start polling once Frappe is ready
  frappe.ready(function () {
    setInterval(poll, POLL_MS);
  });
})();
