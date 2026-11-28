import { check, sleep } from 'k6'
import exec from 'k6/execution'
import http from 'k6/http'

const galleryRoute = /^\/api\/v1\/events\/[1-9][0-9]*\/gallery$/
const operations = ['first', 'deep', 'filtered', 'detail']
const fixtures = [0, 1].map(index => {
  const prefix = 'SCRAPBOOK_GALLERY_' + index + '_'
  const origin = __ENV[prefix + 'ORIGIN']
  const authorization = __ENV[prefix + 'AUTHORIZATION']
  const paths = Object.fromEntries(operations.map(name => [name, __ENV[prefix + name.toUpperCase()]]))
  if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{3,4}$/.test(origin ?? '')
    || !/^Development [a-f0-9]{64}$/.test(authorization ?? '')
    || !galleryRoute.test(paths.first ?? '')
    || !paths.deep?.startsWith(paths.first + '?cursor=')
    || !/^[A-Za-z0-9_-]+$/.test(paths.deep.slice(paths.first.length + 8))
    || paths.filtered !== paths.first + '?filter=testimonial'
    || !paths.detail?.startsWith(paths.first + '/')
    || !/^text-[1-9][0-9]*$/.test(paths.detail.slice(paths.first.length + 1))) {
    throw new Error('Informe as duas fixtures descartáveis de galeria no loopback.')
  }
  return { origin, authorization, paths }
})

export const options = {
  vus: 12,
  duration: '12s',
  systemTags: ['name', 'method', 'status', 'check', 'expected_response', 'error_code'],
  thresholds: {
    ...Object.fromEntries(operations.map(name => ['http_req_duration{name:gallery_' + name + '}', ['p(95)<=500']])),
    http_req_failed: ['rate==0'],
    checks: ['rate==1'],
  },
}

export default function () {
  const fixture = fixtures[(exec.vu.idInTest - 1) % fixtures.length]
  const operation = operations[(exec.vu.idInTest + exec.vu.iterationInScenario) % operations.length]
  const response = http.get(fixture.origin + fixture.paths[operation], {
    headers: { Authorization: fixture.authorization },
    tags: { name: 'gallery_' + operation },
    redirects: 0,
    timeout: '3s',
  })
  check(response, {
    'resposta da galeria no escopo': value => value.status === 200 && value.headers['Cache-Control'] === 'no-store'
      && (operation === 'detail'
        ? value.json('mediaType') === 'text' && typeof value.json('text') === 'string'
        : value.json('items').length === 10 && value.json('hasMore') === true
          && (operation !== 'filtered' || value.json('items').every(item => item.category === 'testimonial'))),
  })
  sleep(0.15)
}
