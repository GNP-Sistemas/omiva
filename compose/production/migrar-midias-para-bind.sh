#!/usr/bin/env bash
# Migração única (PR #209): copia a mídia dos volumes nomeados antigos de uma
# stack para as pastas de MIDIAS_DIR e remove os volumes antigos, para o
# Compose recriá-los como bind mount.
#
# Uso, na raiz do deploy e com a stack que vai ser migrada:
#   sudo P=<projeto> MIDIAS_DIR=<diretório> compose/production/migrar-midias-para-bind.sh
#
#   P           nome do projeto Compose da stack (`docker compose ls -a`);
#               deve ser o mesmo COMPOSE_PROJECT_NAME do .env.
#   MIDIAS_DIR  o mesmo valor que vai no .env da stack.
#   BKP         opcional; onde ficam os .tgz de rollback (padrão /root/backup-midias).
#
# Nada é removido antes de a cópia ser conferida (contagem e bytes iguais).

set -euo pipefail

: "${P:?defina P com o nome do projeto Compose (docker compose ls -a)}"
: "${MIDIAS_DIR:?defina MIDIAS_DIR com o diretório de mídia desta stack}"
BKP="${BKP:-/root/backup-midias}"
F=docker-compose.production.yml
UID_DJANGO=10001

case "$MIDIAS_DIR" in
  /*) ;;
  *) echo "MIDIAS_DIR precisa ser caminho absoluto: $MIDIAS_DIR" >&2; exit 1 ;;
esac
[ -f "$F" ] || { echo "rode na raiz do deploy ($F não encontrado)" >&2; exit 1; }

# volume antigo -> pasta nova
declare -A DESTINO=(
  [production_django_media]=midia
  [production_midia_protegida]=midia_protegida
)

existentes=()
for v in "${!DESTINO[@]}"; do
  if docker volume inspect "${P}_$v" >/dev/null 2>&1; then
    existentes+=("$v")
  else
    echo "aviso: volume ${P}_$v não existe, nada a copiar para ${DESTINO[$v]}/"
  fi
done

echo "== 1. Backup do banco e parada da stack $P"
if [ -n "$(docker compose -p "$P" -f "$F" ps -q postgres 2>/dev/null)" ]; then
  docker compose -p "$P" -f "$F" exec -T postgres backup
else
  echo "aviso: postgres de $P não está rodando, backup do banco pulado"
fi
docker compose -p "$P" -f "$F" down

echo "== 2. Tar de rollback em $BKP"
mkdir -p "$BKP"
for v in "${existentes[@]}"; do
  docker run --rm -v "${P}_$v:/origem:ro" -v "$BKP:/bkp" alpine \
    tar czf "/bkp/${P}_$v.tgz" -C /origem .
done

echo "== 3. Cópia para $MIDIAS_DIR"
for v in "${!DESTINO[@]}"; do
  mkdir -p "$MIDIAS_DIR/${DESTINO[$v]}"
done
for v in "${existentes[@]}"; do
  docker run --rm -v "${P}_$v:/origem:ro" -v "$MIDIAS_DIR/${DESTINO[$v]}:/destino" alpine \
    cp -a /origem/. /destino/
done
docker run --rm -v "$MIDIAS_DIR:/m" alpine chown -R "$UID_DJANGO:$UID_DJANGO" /m
if command -v getenforce >/dev/null && [ "$(getenforce)" = Enforcing ]; then
  chcon -Rt container_file_t "$MIDIAS_DIR"
fi

echo "== 4. Conferência"
# "<arquivos> <bytes>", somando o tamanho de cada arquivo com a mesma
# ferramenta (alpine) dos dois lados.
contar='find /d -type f -exec stat -c %s {} + | awk '\''{n++; s+=$1} END {print n+0, s+0}'\'''
for v in "${existentes[@]}"; do
  origem=$(docker run --rm -v "${P}_$v:/d:ro" alpine sh -c "$contar")
  destino=$(docker run --rm -v "$MIDIAS_DIR/${DESTINO[$v]}:/d:ro" alpine sh -c "$contar")
  echo "$v: origem [$origem] destino [$destino] (arquivos bytes)"
  for medida in "$origem" "$destino"; do
    [[ "$medida" =~ ^[0-9]+\ [0-9]+$ ]] || { echo "conferência de $v falhou; nada foi removido" >&2; exit 1; }
  done
  # O destino pode ter mais se já havia arquivos lá; menos é cópia incompleta.
  if [ "${destino% *}" -lt "${origem% *}" ] || [ "${destino#* }" -lt "${origem#* }" ]; then
    echo "cópia incompleta de $v; nada foi removido" >&2
    exit 1
  fi
done

echo "== 5. Remoção dos volumes antigos (rollback: $BKP)"
for v in "${existentes[@]}"; do
  docker volume rm "${P}_$v"
done

echo "Pronto. Confira MIDIAS_DIR=$MIDIAS_DIR e COMPOSE_PROJECT_NAME=$P no .env e suba:"
echo "  docker compose -f $F build && docker compose -f $F up -d"
