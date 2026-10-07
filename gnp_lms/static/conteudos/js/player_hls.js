/* Player das aulas (issue #195): toca a playlist HLS protegida.
 *
 * As URLs dos segmentos expiram em poucos minutos. Quando um segmento volta
 * com erro (403/410), o player busca a playlist de novo, que vem com URLs
 * novas, e retoma do mesmo ponto. Se a sessão perdeu o acesso, a própria
 * playlist volta 403 e as tentativas param no limite.
 */
(function () {
  'use strict';

  const MAX_RENOVACOES_SEGUIDAS = 3;

  function iniciar(video) {
    const playlist = video.dataset.hlsSrc;
    let renovacoes = 0;

    function retomar(posicao, tocando) {
      video.currentTime = posicao;
      if (tocando) {
        video.play().catch(function () {});
      }
    }

    if (window.Hls && window.Hls.isSupported()) {
      const hls = new window.Hls({
        xhrSetup: function (xhr) {
          xhr.withCredentials = true;
        },
      });
      hls.on(window.Hls.Events.FRAG_LOADED, function () {
        renovacoes = 0;
      });
      hls.on(window.Hls.Events.ERROR, function (_evento, dados) {
        if (!dados.fatal) {
          return;
        }
        if (
          dados.type === window.Hls.ErrorTypes.NETWORK_ERROR &&
          renovacoes < MAX_RENOVACOES_SEGUIDAS
        ) {
          renovacoes += 1;
          const posicao = video.currentTime;
          const tocando = !video.paused;
          hls.once(window.Hls.Events.MANIFEST_PARSED, function () {
            retomar(posicao, tocando);
          });
          hls.loadSource(playlist);
          return;
        }
        if (dados.type === window.Hls.ErrorTypes.MEDIA_ERROR) {
          hls.recoverMediaError();
          return;
        }
        hls.destroy();
      });
      hls.loadSource(playlist);
      hls.attachMedia(video);
      return;
    }

    // Safari/iOS tocam HLS nativamente.
    if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = playlist;
      video.addEventListener('error', function () {
        if (renovacoes >= MAX_RENOVACOES_SEGUIDAS) {
          return;
        }
        renovacoes += 1;
        const posicao = video.currentTime;
        const tocando = !video.paused;
        video.addEventListener(
          'loadedmetadata',
          function () {
            retomar(posicao, tocando);
          },
          { once: true },
        );
        video.src = playlist;
      });
      video.addEventListener('playing', function () {
        renovacoes = 0;
      });
    }
  }

  document.querySelectorAll('video[data-hls-src]').forEach(iniciar);
})();
