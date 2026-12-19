from sc4py.env import env_as_int

# Por operação de socket (conexão e cada leitura), não para a chamada inteira
DEFAULT_HTTP_TIMEOUT = env_as_int("DJANGO_DEFAULT_HTTP_TIMEOUT", 5)

# Prazo total de cada chamada a um Moodle, com a nova tentativa e a leitura do corpo. Libera a thread e o socket
# quando o Moodle envia a resposta aos poucos. Deve ficar abaixo do MOODLE_BATCH_DEADLINE.
HTTP_CALL_DEADLINE = env_as_int("DJANGO_HTTP_CALL_DEADLINE", 10)

# Prazo total para reunir as respostas de todos os Moodles numa requisição (diários, progresso).
# O que não responder a tempo fica de fora e a página é exibida com os demais ambientes.
# Deve ficar abaixo do WORKER_TIMEOUT do Gunicorn e do timeout do navegador em /progresso (15s).
MOODLE_BATCH_DEADLINE = env_as_int("DJANGO_MOODLE_BATCH_DEADLINE", 12)
