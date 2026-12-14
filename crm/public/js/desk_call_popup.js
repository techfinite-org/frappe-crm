/**
 * Frappe Desk – incoming call toast for Exotel (v4).
 * Polls Notification Log every 4 s. Works in /desk without SocketIO.
 *
 * FIX (v4): initialize lastSeen to (now - 120s) instead of now.
 * RCA: If a call arrives in the ~19 s window between the notification being
 * created and the page finishing its first poll, lastSeen = now means
 * creation < lastSeen and the popup is missed forever.
 * Solution: look back 2 min on startup so near-miss calls still trigger the toast.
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
          '<div style="font-weight:600;font-size:14px;color:#111;">📞 Incoming Call</div>' +
          '<div style="font-size:13px;color:#555;margin-top:3px;">' + caller + '</div>' +
        '</div>' +
        '<button onclick="document.getElementById(\'exotel-call-toast\').remove()"' +
          ' style="background:none;border:none;cursor:pointer;color:#aaa;font-size:20px;line-height:1;">' +
          '✕' +
        '</button>' +
      '</div>' +
      '<style>@keyframes slideIn{from{transform:translateX(120%);opacity:0}to{transform:none;opacity:1}}</style>';
    document.body.appendChild(toast);
    setTimeout(function () {
      var el = document.getElementById('exotel-call-toast');
      if (el) el.remove();
    }, 30000);
  }

  /* Return server datetime string shifted by `seconds` (negative = past).
   * frappe.datetime.now_datetime() returns "YYYY-MM-DD HH:MM:SS" in server TZ.
   * We subtract 120 s so the first poll catches calls that arrived just before
   * the page loaded (the gap that caused v2/v3 to miss the popup). */
  function serverNowMinus(seconds) {
    var base = frappe.datetime.now_datetime(); // "YYYY-MM-DD HH:MM:SS"
    // Parse as a local Date then subtract
    var parts = base.split(/[\s:-]/);
    var d = new Date(
      parseInt(parts[0]), parseInt(parts[1]) - 1, parseInt(parts[2]),
      parseInt(parts[3]), parseInt(parts[4]), parseInt(parts[5])
    );
    d.setSeconds(d.getSeconds() - seconds);
    var pad = function(n){ return n < 10 ? '0' + n : '' + n; };
    return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()) +
           ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }

  function poll() {
    if (!frappe || !frappe.session || !frappe.session.user) return;
    if (frappe.session.user === 'Guest') return;

    // On first run: look back 2 minutes so near-miss calls are caught
    if (!lastSeen) {
      lastSeen = serverNowMinus(120);
      console.log(LOG, 'ready. user=' + frappe.session.user + ' lastSeen=' + lastSeen + ' (2 min lookback)');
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
        if (count > 0) {
          var notif = r.message[0];
          // Advance lastSeen so we don't re-show the same notification
          var raw = (notif.creation || '').toString().substring(0, 19);
          // Add 1 second to avoid re-showing if same second
          var parts = raw.split(/[\s:-]/);
          var d = new Date(
            parseInt(parts[0]), parseInt(parts[1])-1, parseInt(parts[2]),
            parseInt(parts[3]), parseInt(parts[4]), parseInt(parts[5])
          );
          d.setSeconds(d.getSeconds() + 1);
          var pad = function(n){ return n<10?'0'+n:''+n; };
          lastSeen = d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())+
                     ' '+pad(d.getHours())+':'+pad(d.getMinutes())+':'+pad(d.getSeconds());

          var caller = (notif.subject || '').replace('Incoming Call from', '').trim();
          console.log(LOG, 'TOAST for', caller, '| new lastSeen =', lastSeen);
          showCallToast(caller);
        }
      },
    });
  }

  setTimeout(function startPolling() {
    if (typeof frappe === 'undefined' || !frappe.session) {
      setTimeout(startPolling, 500); return;
    }
    console.log(LOG, 'starting');
    poll(); // immediate first poll
    setInterval(poll, 4000);
  }, 1500);
})();
