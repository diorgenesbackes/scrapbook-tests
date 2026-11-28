# scrapbook-tests

## Fundação local

Com os repositórios irmãos disponíveis, o runner cria um projeto Compose exclusivo, seleciona portas de loopback e usa credenciais sintéticas. Ele aplica explicitamente a base do Liquibase e exercita indisponibilidade, recuperação, persistência e configuração inválida. Ao terminar, remove os recursos criados para aquela execução.

```sh
python3 docker_stack.py
```

Para acrescentar navegador, teclado e verificação automatizada de acessibilidade, preparar Node 26.13.0, npm 11.20.0 e os navegadores do Playwright.

```sh
npm ci
npm exec -- playwright install chromium firefox webkit
python3 docker_stack.py --browser
```

`npm run test:foundation` exercita somente navegador em uma stack já preparada. Use `PLAYWRIGHT_BASE_URL` para escolher outra porta de `127.0.0.1`. As emulações de Android e iPhone verificam layout e interação. Dispositivos físicos e leitores de tela exigem evidência manual própria. [Ambiente local](../scrapbook-infrastructure/README.md)

## Criação, listagem e edição de eventos

`python3 -B event_stack.py` prepara PostgreSQL e três identidades descartáveis. Exercita criação, repetição, detalhe, paginação, alterações concorrentes da política de abertura, edição concorrente dos detalhes, isolamento, travas, prazos e reversão em caso de falha da auditoria. Acrescente `--browser` para as jornadas Playwright e `--load` para medir criação, listagem, edição de detalhes e alterações de política com k6 em loopback.

## Estado de abertura das lembranças

`python3 -B event_access_stack.py` cria uma cópia descartável do serviço com o relógio de teste montado como arquivo somente leitura. O código e a imagem de publicação usam o relógio do sistema. O teste controla a meia-noite de Brasília sem alterar o relógio do host ou executar um serviço de avisos. Acrescente `--browser` para a jornada Playwright e `--load` para medir consultas abertas e fechadas com k6.

`python3 -B event_gallery_stack.py` verifica a galeria da F11 sobre a API, o PostgreSQL e o catálogo Liquibase em uma stack descartável. Cobre a meia-noite de Brasília, os dois responsáveis e uma conta sem vínculo, a paginação no meio de um conjunto, a confirmação tardia, a continuidade do cursor entre réplicas, os estados do perfil de foto e o fechamento pela API da F03. A massa sintética é própria do laboratório.

Acrescente `--browser` para a jornada no Chromium desktop e no Android emulado, com JUnit em `test-results/event-gallery.xml`. Instale o Playwright e o Chromium pelos comandos de preparação deste repositório. Use `--load-output /private/tmp/scrapbook-gallery-k6.json` para medir a página inicial, a décima sexta página, a listagem filtrada e o detalhe em dois eventos, com 12 usuários virtuais por 12 s. O ensaio verifica p95 de até 500 ms por operação. Estas leituras não transferem mídia.

`python3 -B gallery_photo_stack.py` confirma miniatura, JPEG da versão exata, expiração, Range e contingência do assinador. A F10 gera as variantes no S3 emulado. Uma origem HTTP descartável em loopback valida a assinatura com OpenSSL e lê a versão autorizada. São necessários Docker, AWS CLI, OpenSSL, FFmpeg e FFprobe. Use `--browser` para a jornada em Chromium desktop e Android emulado e `--load-output /private/tmp/scrapbook-gallery-photos-k6.json` para medir separadamente uma página com dez miniaturas e a concessão da imagem, sem download da variante.

`python3 -B gallery_playback_stack.py` valida detalhe e concessão de playback M4A/AAC e MP4/H.264, a versão entregue, Range, expiração e recusa após fechar o evento. A F10 processa as contribuições com a fixture de MediaConvert e S3 emulado. Com `--browser`, Chromium desktop e Android emulado exercitam reprodução, pausa, busca, renovação e navegação entre páginas. A saída registra separadamente o tempo até iniciar e a latência observada na busca. Com `--load-output /private/tmp/scrapbook-gallery-playback-k6.json`, o k6 mede as respostas do detalhe e da concessão, sem transferência do arquivo. A suíte usa Docker, AWS CLI, OpenSSL, FFmpeg e FFprobe.

`python3 -B gallery_closure_stack.py` verifica fechamento, cursor entre réplicas, isolamento do discriminador, rotação do assinador, Range depois da expiração e continuidade de uma transferência já iniciada no loopback. `--browser` acrescenta a jornada de fechamento pela F03 em outra aba. `--load-output /private/tmp/scrapbook-gallery-closure-k6.json` mede página, detalhe e concessão. O laboratório usa a mesma fixture de playback e registra evidência separada da AWS.

`python3 -B event_public_stack.py --browser --load` valida a página dos convidados e o compartilhamento com eventos sintéticos e relógio controlado. O comando sem flags roda HTTP e PostgreSQL para conferir os dois responsáveis, conta sem vínculo, autenticação, estabilidade do código após edição, prazos, campos públicos, headers e telemetria. `--browser` acrescenta Playwright para cópia, seleção manual, decodificação do QR na tela e nos arquivos, dimensão na prévia de impressão e abertura sem sessão. `--load` roda k6 com 200 convidados em dois eventos e mede a página com QR em Chromium, com cache frio, RTT de 150 ms, 1,6 Mbit/s de download e 750 kbit/s de upload. Instale os navegadores da matriz com `npm exec -- playwright install` depois de `npm ci`. O runner fornece os dados sintéticos, o relógio e as portas à suíte e remove a stack descartável ao terminar.

`python3 -B invitation_stack.py --browser --load` valida emissão e substituição do QR do segundo responsável com PostgreSQL, chaves sintéticas e relógio controlado. `--browser` verifica a jornada de emissão e a entrada sem consumo. `--load` mede consulta e emissão com 12 requisições concorrentes e uma consulta sob lock controlado.

`python3 -B invitation_acceptance_stack.py --browser --load` valida prévia e aceite, autorização, corrida pela vaga, borda de expiração, disputa com a trava, rollback e recuperação. `--browser` abre o QR em um contexto independente e recupera uma resposta perdida. `--load` mede prévia e aceite no mesmo convite e em eventos distintos com 12 requisições concorrentes.

## Primeira identificação do convidado

`python3 -B guest_identification_stack.py` sobe uma stack descartável com dois eventos abertos, relógio controlado e aviso sintético. Exercita a primeira identificação por teclado, o retorno, a edição com nova concordância, a troca de categoria e evento, a recuperação com rascunho e os registros locais inválidos. Também cobre link inválido, layout a 320 px e verificações automatizadas de acessibilidade. Em Chromium, mede cinco aberturas com cache frio e rede 4G emulada em cada estado: primeira identificação, retorno e armazenamento indisponível. O runner confere os registros e logs da stack e remove os próprios recursos ao terminar. Prepare os navegadores pelo comando da fundação local.

## Composição e revisão de depoimento em texto

`python3 -B testimonial_stack.py` usa a stack descartável com dois eventos e relógio controlado. Verifica o ingresso pela página pública, a janela, os limites de texto, a revisão, a identificação sintética e o diálogo de descarte. Mede cinco aberturas com cache frio em 4G emulado e registra o tempo de revisão. O runner repete as jornadas de página pública e compartilhamento, confere a persistência e a telemetria e encerra os próprios recursos.

`python3 -B photo_stack.py` acrescenta as jornadas de seleção, troca e remoção de fotos, limites por categoria, legenda, identificação e descarte. Exercita os arquivos de imagem sintéticos em `photos/fixtures`, registra a compatibilidade HEIC por navegador e mede a prontidão e as prévias de 1 e 10 fotos em 4G emulado. Também repete as regressões do depoimento em texto e da página pública.

`python3 -B media_stack.py` exercita seleção e revisão de vídeo e áudio, com fixtures sintéticas em `media/fixtures`. Verifica bordas de duração, compatibilidade de containers e codecs, recuperação, legenda, descarte e privacidade. O runner mede os metadados e a prontidão da prévia em 4G emulado e repete as regressões de fotos, texto e página pública.

`python3 -B camera_stack.py` usa a câmera sintética do Chromium para fotografar, refazer e revisar depoimento e momento. Verifica fallback de arquivo com acesso recusado, falha de captura, descarte e encerramento de trilhas. Mede a prontidão e a liberação de recursos em 4G com Android emulado e repete as regressões da F07 e da página pública.

`python3 -B recording_stack.py` usa câmera e microfone sintéticos no Chromium e no Firefox. Exercita gravação e revisão, falhas, descarte, as bordas de 60 e 300 s com relógio controlado e uma gravação real de 60 s em 4G emulado. Verifica o encerramento das trilhas, os arquivos gerados e a ausência de envio. Também repete as regressões de câmera fotográfica, seleção de mídias, texto e página pública.

## Envio e confirmação de depoimento em texto

`python3 -B submission_stack.py` ativa o envio de texto em uma stack descartável com avisos sintéticos, chave efêmera e relógio controlado. Exercita a confirmação transacional, a recuperação com a mesma tentativa, as bordas da janela, o isolamento e a sanitização da telemetria. Prepare os navegadores pelo comando da fundação local e tenha o k6 instalado para medir 200 envios em dois eventos de teste. O runner usa portas de loopback e encerra os próprios recursos.

## Envio e confirmação de depoimento com foto

`python3 -B photo_submission_stack.py` usa PostgreSQL e um S3 versionado local com SQS, AWS CLI e relógio controlado. Envia uma foto sintética pela autorização HTTP emitida pela API e verifica a associação entre evidência de criação, versão validada, original e recibo. Use `--browser` para executar as jornadas de seleção, captura, interrupção e confirmação no Chromium. Use `--load` para medir admissão, autorização e PUT de 200 fotos em dois eventos com k6. O runner cria e encerra recursos próprios em loopback. A comprovação do comportamento da AWS, IAM, KMS e do CORS publicado pertence ao ensaio em homologação.

## Envio de um momento com conjunto de fotos

`python3 -B moment_photo_submission_stack.py` usa as fixtures do envio de foto, PostgreSQL e Moto em loopback. Exercita conjuntos de uma e dez fotos, manifesto inválido, reconhecimento parcial, autorização por arquivo, último recebimento exatamente às 13h, confirmação integral e saneamento por versão após rejeição ou expiração. O runner confere ordem, legenda, recibo e fatos no banco e encerra os recursos que criou.

## Envio e confirmação de depoimento em áudio

`python3 -B audio_submission_stack.py` usa a stack descartável de mídia para validar MP3, M4A, WAV, Ogg e WebM, os limites de tamanho e duração, a recepção às 13h, o original privado e os fatos de confirmação. Acrescente `--with-browser` para selecionar e gravar áudio no Chromium, retomar o envio e conferir o recibo. Prepare o Chromium pelo comando da fundação local.

`python3 -B mixed_submission_load.py --output /private/tmp/scrapbook-f08-carga` usa k6 para medir 200 tentativas em dois eventos sintéticos, com texto, foto, vídeo e áudio. A pasta de saída deve ser nova. Os relatórios da rodada guardam latência por operação da API, transferência, tempo até o recibo, sobreposição das tentativas, uso de recursos e contagens confirmadas no banco.

## Travamento após primeiro registro

`python3 -B event_structural_lock_stack.py` cria uma stack local e descartável com PostgreSQL, SNS e SQS emulados. Confirma texto e mídia, confere a trava estrutural e a auditoria e exercita rejeição, reentrega do fato, corrida com edição e aceite, revogação de convite e política de abertura. Use `--browser` para acrescentar as jornadas Chromium com os eventos do laboratório. `--load --output /private/tmp/scrapbook-f09-carga.json` mede da confirmação à trava persistida em 100 eventos distintos com até 20 solicitações concorrentes. O relógio da aplicação é real nessas rodadas.

`python3 -B event_structural_lock_recovery_stack.py` exercita falha transacional controlada de consumo, DLQ, resultado terminal, retomada autorizada de um fato pelo mesmo `messageId` e deduplicação da entrega recuperada. `--browser` repete o fluxo com a confirmação de recebimento no Chromium e a mudança visível na configuração após a retomada. O runner instala a restrição temporária apenas em PostgreSQL descartável e confere os resultados para a F13 na Outbox.

`python3 -B event_structural_lock_recovery_stack.py --drain` mede a convergência de 20 confirmações após retirar uma espera controlada no consumidor. `--mixed-output /private/tmp/scrapbook-f09-misto` usa o perfil k6 misto da F08 e mede o commit das duas travas distintas. O runner gera as notificações sintéticas de mídia no relógio da API depois de observar cada versão armazenada. A pasta de saída deve ser nova.

## F10-STORY-001 · Preparação de fotos

Com os candidatos de serviço, UI, infraestrutura e Liquibase em diretórios irmãos, execute no repositório de testes

```sh
python3 -B media_processing_stack.py
```

O comando exige Docker com Compose v2, Liquibase, AWS CLI v2, Python 3 com timezone `America/Sao_Paulo` e `ffmpeg`/`ffprobe` no PATH. Ele cria PostgreSQL, Moto com S3 versionado e SNS/SQS, UI e duas réplicas do serviço com portas próprias em loopback. A suíte descarta contêineres, volumes e massa ao terminar. Em Docker alternativo, selecione o contexto local com `DOCKER_CONTEXT`. Se o Docker rodar em VM, use um `TMPDIR` que ela consiga montar para compartilhar o relógio da fixture.

Para incluir as jornadas Playwright da F08 com seleção e câmera emulada, instale as dependências pelo lockfile e execute

```sh
npm ci
npm exec -- playwright install chromium
python3 -B media_processing_stack.py --browser
```

Esse modo confirma os recibos pela interface em Chromium desktop e Android emulado e verifica a prontidão das duas variantes de cada foto após a jornada. O JUnit do navegador fica em `test-results/photo-submissions.xml`. A variante privada é inspecionada no ambiente descartável via PostgreSQL e S3.

| Critério | Verificação automatizada |
| --- | --- |
| CA1, T09 | Recibos F08 preservados, uma admissão por arquivo confirmado de momento e depoimento, zero trabalhos para texto ou momento rejeitado. |
| CA2, T09 | Orientação nos pixels, proporção, limites de 2.048 e 400 px, JPEG decodificável, fundo branco do PNG transparente, HEIC, foto pequena e ausência de EXIF, XMP e IPTC. |
| CA3, T09 | Estado disponível, referências privadas versionadas, escopo consistente por arquivo, checksum e as duas variantes prontas no mesmo commit. |
| CA4, T10 | Duas réplicas, queda depois das duas escritas no S3 com commit bloqueado, reentrega SNS/SQS após reiniciar, uma única dupla promovida e falha definitiva de integridade com correlação para a F13. O original e o recibo permanecem íntegros. |

O relógio controlado avança a lease da tentativa interrompida. O bloqueio de commit e a divergência temporária do checksum são injetados somente no PostgreSQL descartável. A verificação cobre o armazenamento e a mensageria locais emulados.

### Preparação de áudio da F10 em laboratório

Execute `TMPDIR=/private/tmp python3 -B audio_media_processing_stack.py` com Docker e FFmpeg/ffprobe disponíveis. Acrescente `--browser` após instalar as dependências do Playwright e Chromium para executar as jornadas selecionadas de envio WebM e retomada. A suíte sobe stack descartável em loopback com PostgreSQL, S3 versionado, SNS/SQS e a interface HTTP de contrato do MediaConvert. Usa entradas sintéticas MP3, M4A, WAV, OGG e WebM aceitas pela F08 e publica uma saída M4A/AAC real de referência na fixture. Exercita recibo anterior ao processamento, perda de resposta após `CreateJob`, evento antecipado e duplicado, saída inválida e integridade da variante privada. A verificação do provedor gerenciado e de suas permissões ocorre em homologação.

### Preparação privada de vídeo da F10

Execute `python3 -B video_media_processing_stack.py` para validar a F08 e a F10 com PostgreSQL, S3 versionado, SNS/SQS e uma fixture local do contrato do MediaConvert. O runner gera amostras sintéticas MP4, MOV e WebM e referências H.264/AAC verificáveis com FFmpeg no host. Exercita rotação, preparação de fonte 4:4:4, seleção da faixa de áudio principal, aspecto anamórfico, VFR, limite de resolução, saída muda ou sonora, resultado sem objeto, resposta perdida, reentrega após prontidão e saída inválida. Confira o comportamento real da conversão e dos eventos separadamente em homologação AWS.

Use `--browser` para incluir os envios de MOV e WebM e verificar as variantes prontas no banco após os recibos. O laboratório cria recursos descartáveis em loopback. Consulte o [runner de vídeo F08](video_submission_stack.py) para os pré-requisitos do navegador.

### Prontidão do perfil misto da F10

`python3 -B mixed_submission_load.py --readiness --output /private/tmp/scrapbook-f10-misto` executa o perfil de referência no laboratório descartável. Requer os repositórios irmãos do serviço, UI, infraestrutura e Liquibase, além de Docker, k6, AWS CLI para o Moto local e FFmpeg. Usa PostgreSQL com `track_commit_timestamp`, S3/SNS/SQS emulados e a fixture de contrato do MediaConvert. A notificação sintética registra o instante em que o coletor observa a versão já enviada.

O k6 inicia uma tentativa por convidado, com 100 convidados por evento. Cada evento recebe 25 textos, 25 depoimentos com uma foto, 10 momentos com duas fotos, 20 áudios e 20 vídeos. A rodada totaliza 200 envios e 170 arquivos. A massa usa dois PNGs sintéticos, os tons MP3 e WAV de 3 s e o MP4 H.264 mudo de 640 × 360 e 3 s que já compõem o perfil da F08. O relatório HTTP registra p95 das operações comuns, tempo até o recibo e a sobreposição efetiva. A observação local continua por 300 s após os envios e compara o relógio do banco com o relógio monotônico do executor. Uma diferença superior a 500 ms entre as faixas de offset torna a medição inconclusiva.

Para gerar o mesmo tráfego em ambiente HTTPS autorizado, prepare dois eventos sintéticos exclusivos da rodada, com janela de contribuição aberta. Forneça os códigos dos eventos e do aviso vigente pelas variáveis `SCRAPBOOK_LOAD_PUBLIC_CODE_A`, `SCRAPBOOK_LOAD_PUBLIC_CODE_B` e `SCRAPBOOK_LOAD_NOTICE_CODE`. Use uma pasta nova e informe as origens HTTPS exatas, sem barra final.

```sh
python3 -B mixed_submission_load.py \
  --target "$ORIGEM_DO_AMBIENTE" --storage-origin "$ORIGEM_DOS_PUTS" \
  --output /private/tmp/scrapbook-f10-hlg
```

Nesse modo o ambiente recebe as notificações pelos seus próprios serviços. Depois da janela, um operador com leitura autorizada pode extrair os marcos de confirmação e prontidão com a consulta abaixo. O PostgreSQL precisa ter coletado os horários de commit durante toda a rodada e os eventos precisam conter exclusivamente a massa desse ensaio. Use a sessão padrão do PostgreSQL com conexão configurada fora do comando.

```sh
umask 077
psql -qAtX -v ON_ERROR_STOP=1 -v event_a="$EVENTO_A" -v event_b="$EVENTO_B" \
  -f load/mixed-media-readiness.sql > /private/tmp/scrapbook-f10-hlg/readiness.private.json
python3 -B mixed_media_readiness.py /private/tmp/scrapbook-f10-hlg/readiness.private.json \
  --output /private/tmp/scrapbook-f10-hlg/readiness.json
```

A consulta usa `confirmedAt` do envio e o timestamp do commit que publicou o arquivo com as variantes obrigatórias. Para foto, são `image` e `thumbnail`. Para áudio e vídeo, é `playback`. A evidência comprova o vínculo com a tentativa bem-sucedida, com o perfil ativo e com o objeto derivado. Quando o banco não reteve esse commit, forneça marcos verificados por uma fonte independente com precisão conhecida. A entrada alternativa usa `timingSource: "verified-commit-evidence"`, `observedAt` e uma lista `media` com `id` única, `event` (`A`/`B`), `type` (`photo`/`audio`/`video`), `state` (`ready`/`failed`/`pending`), `confirmedAt` e `readyCommitAt` (null para falha ou pendência). Expresse cada instante em ISO 8601 com fuso, até microssegundos. Registre a origem, a continuidade do relógio e a correspondência dos commits na evidência da rodada.

`readiness.json` apresenta a fração pronta em **até 300 s**, com falhas e pendências entre todas as mídias confirmadas. Os percentis p50, p95 e p99 usam o método de posição por arredondamento para cima para as mídias prontas, inclusive as tardias. O analisador retorna 0 se a coorte completa atingir pelo menos 95%, 1 se ficar abaixo e 2 se a composição, a janela ou a prova dos instantes estiver incompleta ou inválida. Use também `journeys.json` e os checks HTTP para validar a rajada e o recibo. Restrinja os arquivos brutos, incluindo `readiness.private.json`, `samples.jsonl` e `k6.log`, à pasta privada da rodada. A rodada de borda e os serviços reais de homologação exigem medição própria.

### Recuperação operacional da F10

Execute `python3 -B media_pause_stack.py` para verificar dois ciclos de pausa e retomada com os repositórios irmãos do laboratório de fotos. O teste verifica que a confirmação mantém o recibo F08 e a mensagem na Outbox sem admitir trabalho durante a pausa. Após retomar, verifica as variantes privadas e preserva as referências da foto que já estava pronta.

Execute `python3 -B media_recovery_stack.py` com os mesmos pré-requisitos da preparação de fotos e os candidatos de serviço, UI, infraestrutura e Liquibase em diretórios irmãos. Use `history`, `redrive-reopen` ou `cleanup` após o nome do script para executar um caso por vez. O runner cria PostgreSQL e Moto descartáveis em loopback e provisiona um login operacional exclusivo para o CLI. O relógio do serviço e do CLI é substituído no build temporário para testar o horizonte de replay e a idade dos objetos.

| Caso | Evidência |
| --- | --- |
| `history` | Autorização e simulação do CLI, paginação retomável, confirmação original preservada, corte definido antes dos novos envios, admissão pelo recibo quando falta o fato da Outbox, rejeição auditada de prova inconclusiva e atendimento a um envio novo enquanto o worker de histórico está ocupado. |
| `redrive-reopen` | Persistência e recuperação da deduplicação após o horizonte de replay, escopo por evento, simulação sem mutação do trabalho, reabertura de um único ciclo com `expected-cycle`, rejeição de repetição e dois replays da confirmação sem efeitos duplicados. |
| `cleanup` | Limite de retenção, escopo por evento, simulação sem alteração do storage, exclusão da versão registrada, preservação de versões sem vínculo, de originais, de variantes disponíveis e dos recibos F08. |

#### Carga local com recuperação histórica

Execute `python3 -B media_recovery_load.py --output /private/tmp/scrapbook-f10-carga` com os mesmos pré-requisitos da recuperação operacional. Escolha um diretório de saída novo e reserve a máquina para a medição. A stack descartável inicia duas réplicas, com um slot de foto exclusivo para envios novos e um elegível para o histórico em cada réplica.

O cenário usa dois eventos e a mesma foto JPEG sintética de 32 × 32 pixels em todo o lote. Em cada evento, prepara oito envios históricos com cinco arquivos e seis envios novos com um arquivo. A preparação e o upload ficam fora da janela medida. A rajada de notificações dos 12 arquivos novos começa quando há trabalho histórico admitido e ainda em aberto. O runner verifica os 80 arquivos admitidos, os 12 recibos novos e a sobreposição da prontidão nova com a drenagem.

O relatório `readiness.json` registra contagens, p50, p95, p99 e máximo por coorte e por evento. Para o histórico, a latência começa no commit da admissão registrado na auditoria. Para os novos, começa em `confirmedAt`. A prontidão é o commit da promoção das duas variantes no PostgreSQL. A janela é de 300 s por arquivo, com falhas, pendências e amostras sem janela completa. A proporção de 95% em 300 s é avaliada para os novos dentro desse perfil JPEG local. O perfil misto de referência e o MediaConvert real são ensaios separados.

Execute `python3 -B -m unittest -v test_media_recovery_load` para validar os cálculos sem subir a stack.
