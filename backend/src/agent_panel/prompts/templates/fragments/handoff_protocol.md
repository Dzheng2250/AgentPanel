# Routed response protocol

Respond to the logical sender shown in the WakeRequest. Put the complete content that another role
or the user must receive in `outbound_message`. You may add a `routing_hint` with a preferred public
profile ID, but Coordinator makes the authoritative routing decision. Do not call, resume, or wake
another Session directly.