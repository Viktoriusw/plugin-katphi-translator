# Katphi Translator

Plugin gratuito para el navegador [Katphi](https://katphi.com).

| | |
|---|---|
| Identificador | `translator` |
| Versión | 1.0.1 |
| Tipo | Gratuito (incluido en el navegador) |
| Navegador mínimo | 3.6.2 |

Traductor de páginas web que funciona en tu equipo: el texto nunca sale del navegador. Usa el motor Bergamot y los modelos de Firefox Translations, que se descargan una vez por idioma.

## Funciones

- Traducción 100 % local con Bergamot (Marian NMT en WebAssembly)
- Más de 50 idiomas, con pivote por el inglés cuando no hay modelo directo
- Detección automática del idioma (CLD2)
- Conserva el formato de la página y traduce el contenido que se carga después
- Traducir siempre / nunca por idioma y por sitio
- Traducción de texto seleccionado
- Modelos descargados bajo demanda y disponibles sin conexión
- Órdenes para el asistente de IA y el control por voz («traduce esta página al inglés»)

## Componentes de terceros

`web/vendor/` incluye el motor Bergamot y el detector CLD2 de Firefox (MPL 2.0) y fzstd
(MIT); sus licencias están en esa carpeta. Los modelos se descargan de Remote Settings de
Mozilla y no forman parte de este repositorio.

## Instalación

Viene incluido en el navegador (carpeta `plugins/`). No necesita cuenta ni licencia.

## Licencia

Código abierto con licencia [MIT](LICENSE). Forma parte de
[Katphi Browser](https://github.com/Viktoriusw/katphi-browser): el navegador y todos sus plugins
son de código abierto.
