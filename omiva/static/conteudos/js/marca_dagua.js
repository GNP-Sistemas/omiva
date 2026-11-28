/* Marca d'água dinâmica do player das aulas (issue #196).
 *
 * Mostra e-mail, ID do usuário e data/hora sobre o vídeo, mudando de posição
 * de tempos em tempos para dificultar o recorte de gravações de tela. Os dados
 * são lidos uma vez na inicialização, então apagar os data-* não muda nada.
 *
 * Se a marca for removida, escondida ou deslocada (DevTools, CSS injetado), o
 * vídeo é pausado e a marca é recriada. Isso só dificulta: quem desliga o JS
 * fica sem player, mas quem pausa o script no depurador ainda escapa.
 *
 * A tela cheia é feita no contêiner do vídeo, e não no <video>, senão a marca
 * some. No iPhone, onde só o <video> pode ir para tela cheia, o contêiner
 * ocupa a tela via CSS.
 */
(function () {
  'use strict';

  const INTERVALO_VERIFICACAO_MS = 1000;
  const INTERVALO_MIN_MOVIMENTO_MS = 6000;
  const INTERVALO_MAX_MOVIMENTO_MS = 12000;
  const INTERVALO_MIN_RECONSTRUCAO_MS = 1000;
  const OPACIDADE_MINIMA = 0.2;
  const CLASSE_TELA_CHEIA_SIMULADA = 'aula-video-wrapper--tela-cheia';
  const CLASSE_BODY_TELA_CHEIA_SIMULADA = 'aula-tela-cheia-ativa';

  // Aplicados inline com !important, que vence qualquer regra de folha de
  // estilo injetada.
  const ESTILOS_FIXOS = {
    display: 'block',
    visibility: 'visible',
    opacity: '0.5',
    position: 'absolute',
    'z-index': '2',
    right: 'auto',
    bottom: 'auto',
    margin: '0',
    width: 'auto',
    height: 'auto',
    'max-width': '100%',
    overflow: 'visible',
    'white-space': 'normal',
    'overflow-wrap': 'anywhere',
    transform: 'none',
    filter: 'none',
    'clip-path': 'none',
    'mix-blend-mode': 'normal',
    color: 'rgba(255, 255, 255, 0.9)',
    '-webkit-text-fill-color': 'rgba(255, 255, 255, 0.9)',
    'font-size': 'clamp(0.7rem, 1.6vw, 1rem)',
    'pointer-events': 'none',
    'user-select': 'none',
  };

  function elementoEmTelaCheia() {
    return document.fullscreenElement || document.webkitFullscreenElement;
  }

  function iniciar(video) {
    const wrapper = video.closest('.aula-video-wrapper');
    const botaoTelaCheia = wrapper.querySelector('[data-tela-cheia]');
    const email = video.dataset.marcaEmail;
    const usuario = video.dataset.marcaUsuario;
    const fuso = video.dataset.marcaFuso;
    // Hora do servidor no carregamento da página, avançada pelo relógio
    // monotônico: mudar a hora do aparelho não altera a marca.
    const inicioServidorMs = Number(video.dataset.marcaInicio) * 1000;
    const inicioLocalMs = performance.now();
    const formatoData = new Intl.DateTimeFormat('pt-BR', {
      timeZone: fuso,
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });

    let marca = null;
    let textoAtual = '';
    let posicao = { top: 0, left: 0 };
    let adulterada = false;
    let ultimaReconstrucaoMs = 0;

    function textoMarca() {
      const agora = new Date(inicioServidorMs + performance.now() - inicioLocalMs);
      const dataHora = formatoData.format(agora).replace(',', '');
      return email + ' · ID ' + usuario + ' · ' + dataHora;
    }

    function aplicarPosicao() {
      marca.style.setProperty('top', posicao.top + '%', 'important');
      marca.style.setProperty('left', posicao.left + '%', 'important');
    }

    function sortearPosicao() {
      const larguraLivre = 1 - marca.offsetWidth / wrapper.clientWidth;
      const alturaLivre = 1 - marca.offsetHeight / wrapper.clientHeight;
      posicao = {
        top: Math.random() * Math.max(alturaLivre, 0) * 100,
        left: Math.random() * Math.max(larguraLivre, 0) * 100,
      };
      aplicarPosicao();
    }

    function construir() {
      if (marca) {
        marca.remove();
      }
      if (video.parentElement !== wrapper) {
        wrapper.prepend(video);
      }
      marca = document.createElement('div');
      marca.className = 'aula-marca-dagua';
      marca.setAttribute('aria-hidden', 'true');
      Object.keys(ESTILOS_FIXOS).forEach(function (propriedade) {
        marca.style.setProperty(propriedade, ESTILOS_FIXOS[propriedade], 'important');
      });
      textoAtual = textoMarca();
      marca.textContent = textoAtual;
      wrapper.appendChild(marca);
      aplicarPosicao();
      ultimaReconstrucaoMs = performance.now();
    }

    function marcaIntegra() {
      if (!marca.isConnected || marca.parentElement !== wrapper) {
        return false;
      }
      if (video.parentElement !== wrapper || marca.textContent !== textoAtual) {
        return false;
      }
      const estilo = getComputedStyle(marca);
      if (
        estilo.display === 'none' ||
        estilo.visibility !== 'visible' ||
        Number(estilo.opacity) < OPACIDADE_MINIMA
      ) {
        return false;
      }
      const caixaMarca = marca.getBoundingClientRect();
      const caixaWrapper = wrapper.getBoundingClientRect();
      return (
        caixaMarca.width > 0 &&
        caixaMarca.height > 0 &&
        caixaMarca.left >= caixaWrapper.left - 1 &&
        caixaMarca.top >= caixaWrapper.top - 1 &&
        caixaMarca.right <= caixaWrapper.right + 1 &&
        caixaMarca.bottom <= caixaWrapper.bottom + 1
      );
    }

    function verificar() {
      // Com o wrapper fora da tela (aba em segundo plano, layout recolhido)
      // as medidas zeram; não há o que conferir.
      if (wrapper.clientWidth === 0) {
        return;
      }
      if (marcaIntegra()) {
        adulterada = false;
        return;
      }
      // Mudança de tamanho (giro do celular, texto quebrando em mais linhas)
      // pode deixar a marca para fora; reposicionar resolve sem pausar.
      if (marca.isConnected && marca.parentElement === wrapper) {
        sortearPosicao();
        if (marcaIntegra()) {
          return;
        }
      }
      adulterada = true;
      video.pause();
      // O limite evita um laço de reconstrução quando uma regra injetada
      // esconde a marca de um jeito que os estilos inline não cobrem.
      if (performance.now() - ultimaReconstrucaoMs >= INTERVALO_MIN_RECONSTRUCAO_MS) {
        construir();
      }
    }

    function atualizarTexto() {
      const texto = textoMarca();
      if (texto !== textoAtual && marcaIntegra()) {
        textoAtual = texto;
        marca.textContent = texto;
      }
    }

    function agendarMovimento() {
      const espera =
        INTERVALO_MIN_MOVIMENTO_MS +
        Math.random() * (INTERVALO_MAX_MOVIMENTO_MS - INTERVALO_MIN_MOVIMENTO_MS);
      setTimeout(function () {
        if (marcaIntegra()) {
          sortearPosicao();
        }
        agendarMovimento();
      }, espera);
    }

    // Tela cheia ----------------------------------------------------------

    function telaCheiaSimuladaAtiva() {
      return wrapper.classList.contains(CLASSE_TELA_CHEIA_SIMULADA);
    }

    function emTelaCheia() {
      return elementoEmTelaCheia() === wrapper || telaCheiaSimuladaAtiva();
    }

    function alternarTelaCheiaSimulada(ativar) {
      wrapper.classList.toggle(CLASSE_TELA_CHEIA_SIMULADA, ativar);
      document.body.classList.toggle(CLASSE_BODY_TELA_CHEIA_SIMULADA, ativar);
      atualizarBotao();
      sortearPosicao();
    }

    function entrarTelaCheia() {
      if (wrapper.requestFullscreen) {
        return wrapper.requestFullscreen().catch(function () {
          alternarTelaCheiaSimulada(true);
        });
      }
      if (wrapper.webkitRequestFullscreen) {
        wrapper.webkitRequestFullscreen();
        return Promise.resolve();
      }
      alternarTelaCheiaSimulada(true);
      return Promise.resolve();
    }

    function sairTelaCheia() {
      if (telaCheiaSimuladaAtiva()) {
        alternarTelaCheiaSimulada(false);
      } else if (document.exitFullscreen) {
        document.exitFullscreen().catch(function () {});
      } else if (document.webkitExitFullscreen) {
        document.webkitExitFullscreen();
      }
    }

    function atualizarBotao() {
      const ativa = emTelaCheia();
      botaoTelaCheia.setAttribute('aria-pressed', ativa ? 'true' : 'false');
      botaoTelaCheia.setAttribute(
        'aria-label',
        ativa ? botaoTelaCheia.dataset.rotuloSair : botaoTelaCheia.dataset.rotuloEntrar,
      );
      botaoTelaCheia.title = botaoTelaCheia.getAttribute('aria-label');
      const icone = botaoTelaCheia.querySelector('i');
      icone.classList.toggle('bi-fullscreen', !ativa);
      icone.classList.toggle('bi-fullscreen-exit', ativa);
    }

    function aoMudarTelaCheia() {
      // O botão nativo do <video> (Firefox) põe só o vídeo em tela cheia,
      // sem a marca: refaz no contêiner.
      if (elementoEmTelaCheia() === video) {
        const sair = document.exitFullscreen
          ? document.exitFullscreen()
          : Promise.resolve(document.webkitExitFullscreen());
        sair.then(entrarTelaCheia).catch(function () {});
        return;
      }
      atualizarBotao();
      sortearPosicao();
    }

    botaoTelaCheia.addEventListener('click', function () {
      if (emTelaCheia()) {
        sairTelaCheia();
      } else {
        entrarTelaCheia();
      }
    });
    document.addEventListener('fullscreenchange', aoMudarTelaCheia);
    document.addEventListener('webkitfullscreenchange', aoMudarTelaCheia);
    document.addEventListener('keydown', function (evento) {
      if (evento.key === 'Escape' && telaCheiaSimuladaAtiva()) {
        alternarTelaCheiaSimulada(false);
      }
    });
    // iPhone: o player nativo em tela cheia não mostra a marca.
    video.addEventListener('webkitbeginfullscreen', function () {
      video.webkitExitFullscreen();
      alternarTelaCheiaSimulada(true);
    });
    // Picture-in-picture também tira o vídeo de baixo da marca.
    video.addEventListener('enterpictureinpicture', function () {
      document.exitPictureInPicture().catch(function () {});
    });

    // Reprodução ----------------------------------------------------------

    video.addEventListener('play', function () {
      verificar();
      if (adulterada) {
        video.pause();
      }
    });

    construir();
    sortearPosicao();
    atualizarBotao();
    agendarMovimento();
    setInterval(function () {
      verificar();
      atualizarTexto();
    }, INTERVALO_VERIFICACAO_MS);
    new MutationObserver(verificar).observe(wrapper, {
      attributes: true,
      characterData: true,
      childList: true,
      subtree: true,
    });
    window.addEventListener('resize', sortearPosicao);
  }

  document.querySelectorAll('video[data-marca-email]').forEach(iniciar);
})();
