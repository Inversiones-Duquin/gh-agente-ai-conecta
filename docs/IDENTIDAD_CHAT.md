# Identidad del chat de Conecta

## Propagación desplegada

El frontend envía `data.customer_id` como cadena con el ID del usuario de
Conecta. La Lambda de entrada exige un entero positivo en ese campo y publica
su valor como `userId`, conservando el ID de WebSocket como `connectionId`.
La Lambda de procesamiento envía a AgentCore `userId` y `customer_id` con el
mismo valor y mantiene `connectionId` para devolver la respuesta. Los campos
de identidad prevalecen sobre valores incluidos en `modelKwargs`.

Ejemplo: para el usuario 7 y la conexión `abc`, AgentCore recibe `userId: "7"`,
`customer_id: "7"` y `connectionId: "abc"`.

La validación anterior comprueba solamente el formato. El cliente puede alterar
`customer_id`; no se ha verificado su identidad ni el permiso `ai_chat.ver` en
AWS. Una clave compartida del agente no identifica por sí sola a cada usuario.
El `actor_id` de AgentCore Memory sigue obteniéndose del header configurado por
el runtime y, si no está presente, utiliza `user`; este cambio no lo modifica.

## Publicación

`lambda/chat/incoming.py` y `lambda/chat/request.py` parten del código que estaba
desplegado en las Lambdas al preparar el cambio. Su actualización requiere
publicar cada archivo como `index.py` en su respectiva Lambda, conservando las
dependencias, capas y configuración existentes. El `build.py` del agente no
publica estas Lambdas. Comprobar versión y rutas antes de desplegar y probar la
solicitud de un usuario autorizado en el ambiente correspondiente.

El 15/12/2026 se publicaron ambas Lambdas en `us-east-2` y se desplegó el
artefacto `agent-v257.zip` como versión 297 del runtime. Una prueba WebSocket con
`customer_id: "1"` recibió una respuesta con `userId: "1"`. Esa prueba verifica
la propagación, no la autenticación del usuario. Si una solicitud no incluye un
`customer_id` válido, las Lambdas la rechazan.

## Retiro del código de WhatsApp

El 16/12/2026 se revisaron los siete días de registros disponibles de
`request-handler-lambda` sin encontrar eventos que mencionen WhatsApp. Las
otras cinco Lambdas inspeccionadas no contenían referencias a ese canal y el
tema SNS tenía dos suscripciones SQS, filtradas para `IN` y `OUT`, sin una
suscripción para `WHATSAPP_OUT`. Este alcance no permite descartar usos fuera de
la cuenta, región o periodo revisados.

Se retiraron del código del procesador la rama de WhatsApp y su publicación a
SNS. Para aplicar la limpieza en AWS se debe desplegar la Lambda; no requiere
modificar los recursos SNS ni SQS.

## Correlación de solicitudes

Cada `run` lleva `data.requestId`, generado por el frontend. La Lambda de
procesamiento lo incorpora al payload interno y lo devuelve en la raíz de los
frames finales, de error y de streaming, incluidos errores de procesamiento SQS.
La Lambda de salida reenvía el frame completo. El cliente solo acepta frames
con el `requestId` de la solicitud activa: una respuesta que llega tras el
timeout no puede cerrar ni contaminar una consulta posterior de la misma sesión.

Primero se despliega `request-handler-lambda`; después, el frontend que exige el
ID. Si se invierte el orden, el frontend ignorará las respuestas del handler
anterior. El timeout del navegador no cancela la ejecución de AWS ni evita el
consumo que esta siga generando. La correlación no autentica al usuario.
