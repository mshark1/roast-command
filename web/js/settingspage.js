// Settings (settings.html): every option of this browser on one page. The dialog from the cog (js/settings.js) shows the
// same sections for a quick change; both are drawn by fillSettings, so they cannot drift apart.
import { fillSettings } from './settings.js';
import { soundApi } from './alerts.js';

fillSettings(document.getElementById('settings'), { sound: soundApi, page: true });
