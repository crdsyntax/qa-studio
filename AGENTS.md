# QA Studio — instrucciones para agentes

- Contrato del motor, comandos y límites: `README.md` y `engine/README.md`.
- Para crear casos de prueba a partir de una app Android ya instalada, sin código fuente ni
  build, leer y seguir `.agents/skills/qa-studio-app-scan/SKILL.md`.
- El escaneo se ejecuta con `device scan` y requiere `adb`, un dispositivo Android con
  depuración USB autorizada y Python 3.10 o superior.
- No compilar, no instalar APK y no inventar selectores. El escaneo es de solo lectura y los
  selectores deben provenir de `scan.json`.
