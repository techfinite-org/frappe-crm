/**
 * Frappe Desk – incoming call toast for Exotel (v3-debug).
 * Polls Notification Log every 4 s. Works in /desk without SocketIO.
 */
(function deskCallPopup() {
  if (window.__exotelPopupRunning) return;
  window.__exotelPopupRunning = true;

  var LOG = '[ExotelPopup]';
  var lastSeen = null;

  function showCallToast(caller) {
    var old = document.getElementById('exotel-call-toast');
    if (old) old.remove();
    var toast = document.createElement('div');
    toast.id = 'exotel-call-toast';
    toast.innerHTML =
      '<div style="position:fixed;bottom:24px;right:24px;z-index:99999;' +
        'background:#fff;border-radius:12px;padding:16px 20px;' +
        'box-shadow:0 8px 32px rgba(0,0,0,0.18);' +
        'display:flex;align-items:center;gap:14px;min-width:260px;max-width:340px;' +
        'border-left:4px solid #22c55e;font-family:inherit;' +
        'animation:slideIn .3s ease;">' +
        '<div style="width:42px;height:42px;border-radius:50%;background:#dcfce7;' +
          'display:flex;align-items:center;justify-content:center;flex-shrink:0;">' +
          '<svg width="20" height="20" viewBox="0 0 24 24" fill="none"' +
          ' stroke="#22c55e" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">' +
            '<path d="M22 16.92v3a2 2 0 01-2.18 2 19.79 19.79 0 01-8.63-3.07A19.5 19.5 0 013.07' +
            ' 9.8 19.79 19.79 0 01.14 1.18 2 2 0 012.12 0h3a2 2 0 012 1.72 12.84 12.84 0 00.7' +
            ' 2.81 2 2 0 01-.45 2.11L6.09 7.91a16 16 0 006 6l1.27-1.27a2 2 0 012.11-.45 12.84' +
            ' 12.84 0 002.81.7A2 2 0 0122 14.92z"/>' +
          '</svg>' +
        '</div>' +
        '<div style="flex:1;">' +
          '<div style="font-weight:600;font-size:14px;color:#111;">Incoming Call</div>' +
          '<div style="font-size:13px;color:#555;margin-top:3px;">' + caller + '</div>' +
        '</div>' +
        '<button onclick="document.getElementById(\'exotel-call-toast\').remove()"' +
          ' style="background:none;border:none;cursor:pointer;color:#aaa;font-size:20px;line-height:1;">' +
          'x' +
        '</button>' +
      '</div>' +
      '<style>@keyframes slideIn{from{transform:translateX(120%);opacity:0}to{transform:none;opacity:1}}</style>';
    document.body.appendChild(toast);
    setTimeout(function () { var el = document.getElementById('exotel-call-toast'); if (el) el.remove(); }, 30000);
  }

  function poll() {
    if (!frappe || !frappe.session || !frappe.session.user) return;
    if (frappe.session.user === 'Guest') return;
    if (!lastSeen) {
      lastSeen = frappe.datetime.now_datetime();
      console.log(LOG, 'ready. user=' + frappe.session.user + ' lastSeen=' + lastSeen);
      return;
    }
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
        var count = r && r.message ? r.message.length : 0;
        console.log(LOG, 'poll since=' + since + ' found=' + count);
        if (count > 0) {
          var notif = r.message[0];
          lastSeen = (notif.creation || '').toString().substring(0, 19);
          var caller = (notif.subject || '').replace('Incoming Call from', '').trim();
          console.log(LOG, 'TOAST for', caller);
          showCallToast(caller);
        }
      },
    });
  }

  setTimeout(function startPolling() {
    if (typeof frappe === 'undefined' || !frappe.session) { setTimeout(startPolling, 500); return; }
    console.log(LOG, 'starting');
    setInterval(poll, 4000);
  }, 1500);
})();
