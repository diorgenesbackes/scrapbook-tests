import { check, sleep } from 'k6'
import exec from 'k6/execution'
import http from 'k6/http'

const origin = __ENV.SCRAPBOOK_GALLERY_ORIGIN
const authorization = __ENV.SCRAPBOOK_GALLERY_AUTHORIZATION
const event = __ENV.SCRAPBOOK_GALLERY_EVENT
const audio = __ENV.SCRAPBOOK_GALLERY_AUDIO
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{3,4}$/.test(origin ?? '')
  || !/^Development [a-f0-9]{64}$/.test(authorization ?? '')
  || [event, audio].some(id => !/^[1-9][0-9]*$/.test(id ?? ''))) {
  throw new Error('Informe o ambiente descartável da galeria no loopback.')
}

const operations = ['gallery_page', 'gallery_detail', 'gallery_grant']
export const options = {
  vus: 12,
  duration: '12s',
  systemTags: ['name', 'method', 'status', 'check', 'expected_response', 'error_code'],
  thresholds: {
    ...Object.fromEntries(operations.map(name => ['http_req_duration{name:' + name + '}', ['p(95)<=500']])),
    http_req_failed: ['rate==0'],
    checks: ['rate==1'],
  },
}

export default function () {
  const index = (exec.vu.idInTest + exec.vu.iterationInScenario) % operations.length
  const base = `${origin}/api/v1/events/${event}/gallery`
  const detail = `${base}/file-${audio}`
  const parameters = { headers: { Authorization: authorization }, tags: { name: operations[index] },
    redirects: 0, timeout: '3s' }
  const response = index === 2
    ? http.post(detail + '/media-access', JSON.stringify({ variant: 'playback' }), {
      ...parameters, headers: { ...parameters.headers, Origin: origin, 'Content-Type': 'application/json' },
    })
    : http.get(index === 0 ? base : detail, parameters)
  check(response, {
    'resposta de galeria protegida': value => value.status === 200 && value.headers['Cache-Control'] === 'no-store'
      && (index === 0 ? value.json('items').length === 10
        : index === 1 ? value.json('mediaType') === 'audio' : value.json('contentType') === 'audio/mp4'),
  })
  sleep(0.15)
}
