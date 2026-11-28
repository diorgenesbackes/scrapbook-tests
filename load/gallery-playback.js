import { check, sleep } from 'k6'
import exec from 'k6/execution'
import http from 'k6/http'

const origin = __ENV.SCRAPBOOK_GALLERY_ORIGIN
const authorization = __ENV.SCRAPBOOK_GALLERY_AUTHORIZATION
const event = __ENV.SCRAPBOOK_GALLERY_EVENT
const files = [__ENV.SCRAPBOOK_GALLERY_AUDIO, __ENV.SCRAPBOOK_GALLERY_VIDEO]
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{3,4}$/.test(origin ?? '')
  || !/^Development [a-f0-9]{64}$/.test(authorization ?? '')
  || !/^[1-9][0-9]*$/.test(event ?? '')
  || files.some(file => !/^[1-9][0-9]*$/.test(file ?? ''))) {
  throw new Error('Informe as fixtures de reprodução descartáveis no loopback.')
}
const formats = ['audio', 'video']

export const options = {
  vus: 12,
  duration: '12s',
  systemTags: ['name', 'method', 'status', 'check', 'expected_response', 'error_code'],
  thresholds: {
    'http_req_duration{name:playback_detail}': ['p(95)<=500'],
    'http_req_duration{name:playback_grant}': ['p(95)<=500'],
    http_req_failed: ['rate==0'],
    checks: ['rate==1'],
  },
}

export default function () {
  const index = exec.vu.idInTest % files.length
  const url = `${origin}/api/v1/events/${event}/gallery/file-${files[index]}`
  const detail = (exec.vu.idInTest + exec.vu.iterationInScenario) % 2 === 0
  const response = detail
    ? http.get(url, { headers: { Authorization: authorization }, tags: { name: 'playback_detail' },
      redirects: 0, timeout: '3s' })
    : http.post(url + '/media-access', JSON.stringify({ variant: 'playback' }), {
      headers: { Authorization: authorization, Origin: origin, 'Content-Type': 'application/json' },
      tags: { name: 'playback_grant' }, redirects: 0, timeout: '3s',
    })
  check(response, {
    'resposta protegida de playback': value => value.status === 200 && value.headers['Cache-Control'] === 'no-store'
      && (detail ? value.json('mediaType') === formats[index] && value.json('durationSeconds') > 0
        : value.json('contentType') === formats[index] + '/mp4' && typeof value.json('url') === 'string'),
  })
  sleep(0.15)
}
