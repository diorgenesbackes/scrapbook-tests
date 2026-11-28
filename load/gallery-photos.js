import { check, sleep } from 'k6'
import exec from 'k6/execution'
import http from 'k6/http'

const origin = __ENV.SCRAPBOOK_GALLERY_ORIGIN
const authorization = __ENV.SCRAPBOOK_GALLERY_AUTHORIZATION
const event = __ENV.SCRAPBOOK_GALLERY_EVENT
const file = __ENV.SCRAPBOOK_GALLERY_PHOTO
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{3,4}$/.test(origin ?? '')
  || !/^Development [a-f0-9]{64}$/.test(authorization ?? '')
  || !/^[1-9][0-9]*$/.test(event ?? '')
  || !/^[1-9][0-9]*$/.test(file ?? '')) {
  throw new Error('Informe a fixture descartável de fotos no loopback.')
}
const page = `${origin}/api/v1/events/${event}/gallery?filter=moment`
const grant = `${origin}/api/v1/events/${event}/gallery/file-${file}/media-access`

export const options = {
  vus: 12,
  duration: '12s',
  systemTags: ['name', 'method', 'status', 'check', 'expected_response', 'error_code'],
  thresholds: {
    'http_req_duration{name:gallery_ten_thumbnails}': ['p(95)<=500'],
    'http_req_duration{name:gallery_photo_grant}': ['p(95)<=500'],
    http_req_failed: ['rate==0'],
    checks: ['rate==1'],
  },
}

export default function () {
  const list = (exec.vu.idInTest + exec.vu.iterationInScenario) % 2 === 0
  const response = list
    ? http.get(page, { headers: { Authorization: authorization }, tags: { name: 'gallery_ten_thumbnails' },
      redirects: 0, timeout: '3s' })
    : http.post(grant, JSON.stringify({ variant: 'image' }), {
      headers: { Authorization: authorization, Origin: origin, 'Content-Type': 'application/json' },
      tags: { name: 'gallery_photo_grant' }, redirects: 0, timeout: '3s',
    })
  check(response, {
    'resposta privada válida': value => value.status === 200 && value.headers['Cache-Control'] === 'no-store'
      && (list ? value.json('items').length === 10
        && value.json('items').every(item => item.mediaType === 'photo' && typeof item.thumbnail?.url === 'string')
        : value.json('contentType') === 'image/jpeg' && typeof value.json('url') === 'string'),
  })
  sleep(0.15)
}
