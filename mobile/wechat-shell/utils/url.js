const ORIGIN = 'https://care.ican.vip';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function careUrl(options = {}) {
  // Fixed destination; arbitrary redirects and credentials are never accepted.
  const hospital = options.hospital;
  const resident = options.resident;
  if (typeof hospital !== 'string' || !UUID.test(hospital)) return ORIGIN + '/care';
  let url = ORIGIN + '/care?hospital=' + encodeURIComponent(hospital);
  if (typeof resident === 'string' && UUID.test(resident)) url += '&resident=' + encodeURIComponent(resident);
  return url;
}

module.exports = { careUrl };
