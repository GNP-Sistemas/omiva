/* Progresso da aula (issue #223): retoma o vídeo de onde o aluno parou e
 * envia a posição ao servidor a cada INTERVALO_MS tocando, ao pausar, ao
 * terminar e ao sair da página.
 *
 * Só age em <video data-progresso-url>, que o template só marca quando o
 * aluno possui a aula e o vídeo tem duração conhecida.
 */
(function () {
  'use strict';

  const INTERVALO_MS = 15000;
  // Perto do fim, retomar dali não ajuda: o vídeo recomeça do início.
  const MARGEM_FIM_SEGUNDOS = 10;

  function iniciar(video) {
    const url = video.dataset.progressoUrl;
    const token = video.dataset.progressoCsrf;
    const inicio = Number(video.dataset.progressoPosicao) || 0;
    let ultimaEnviada = null;
    let ultimoEnvio = 0;

    function enviar() {
      const posicao = Math.floor(video.currentTime);
      if (!Number.isFinite(posicao) || posicao === ultimaEnviada) {
        return;
      }
      ultimaEnviada = posicao;
      ultimoEnvio = Date.now();
      // keepalive deixa o envio terminar mesmo com a página fechando; o
      // sendBeacon não serve porque não manda o cabeçalho do CSRF.
      fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: true,
        headers: { 'X-CSRFToken': token },
        body: new URLSearchParams({ posicao: String(posicao) }),
      }).catch(function () {
        ultimaEnviada = null;
      });
    }

    video.addEventListener(
      'loadedmetadata',
      function () {
        if (inicio > 0 && inicio < video.duration - MARGEM_FIM_SEGUNDOS) {
          video.currentTime = inicio;
        }
      },
      { once: true },
    );
    video.addEventListener('timeupdate', function () {
      if (!video.paused && Date.now() - ultimoEnvio >= INTERVALO_MS) {
        enviar();
      }
    });
    video.addEventListener('pause', enviar);
    video.addEventListener('ended', enviar);
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'hidden') {
        enviar();
      }
    });
    window.addEventListener('pagehide', enviar);
  }

  document.querySelectorAll('video[data-progresso-url]').forEach(iniciar);
})();
