# Identidad del chat de Conecta

## Cambio preparado localmente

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

## Publicación pendiente

`lambda/chat/incoming.py` y `lambda/chat/request.py` parten del código que estaba
desplegado en las Lambdas al preparar el cambio. Su actualización requiere
publicar cada archivo como `index.py` en su respectiva Lambda, conservando las
dependencias, capas y configuración existentes. El `build.py` del agente no
publica estas Lambdas. Comprobar versión y rutas antes de desplegar y probar la
solicitud de un usuario autorizado en el ambiente correspondiente.

Los cambios locales no modifican AWS hasta que se publiquen. Si una solicitud
no incluye un `customer_id` válido, las Lambdas la rechazan.
