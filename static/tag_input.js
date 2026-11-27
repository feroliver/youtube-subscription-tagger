// Lista desplegable de sugerencias para campos donde se escriben tags separados por coma.
// Uso: TagInput.attach(input, () => listaDeTags)
// Teclas: ↑ ↓ para moverse, Enter o Tab para elegir, Esc para cerrar la lista.
window.TagInput = (function () {
    function escapeHtml(text) {
        return String(text ?? '')
            .replaceAll('&', '&amp;')
            .replaceAll('<', '&lt;')
            .replaceAll('>', '&gt;')
            .replaceAll('"', '&quot;');
    }

    function attach(input, getTags) {
        const list = document.createElement('ul');
        list.className = 'tag-suggest';
        list.setAttribute('role', 'listbox');
        list.hidden = true;
        input.setAttribute('autocomplete', 'off');
        input.setAttribute('aria-autocomplete', 'list');
        input.insertAdjacentElement('afterend', list);

        let items = [];
        let active = -1;

        const parts = () => input.value.split(',');
        const fragment = () => parts()[parts().length - 1].trim();

        function hide() {
            list.hidden = true;
            items = [];
            active = -1;
        }

        function paint() {
            list.querySelectorAll('li').forEach((li, index) => li.classList.toggle('active', index === active));
        }

        function render() {
            const typed = fragment().toLowerCase();
            if (!typed) {
                hide();
                return;
            }
            const alreadyUsed = new Set(parts().slice(0, -1).map(tag => tag.trim().toLowerCase()));
            items = (getTags() || [])
                .filter(tag => {
                    const lower = tag.toLowerCase();
                    return lower.includes(typed) && lower !== typed && !alreadyUsed.has(lower);
                })
                .sort((a, b) =>
                    (b.toLowerCase().startsWith(typed) - a.toLowerCase().startsWith(typed))
                    || a.localeCompare(b, 'es', { sensitivity: 'base' }))
                .slice(0, 8);
            if (!items.length) {
                hide();
                return;
            }
            active = 0;
            list.innerHTML = items
                .map((tag, index) => `<li role="option" data-index="${index}">${escapeHtml(tag)}</li>`)
                .join('');
            paint();
            list.hidden = false;
        }

        function pick(index) {
            if (index < 0 || index >= items.length) return;
            const pieces = parts();
            pieces[pieces.length - 1] = (pieces.length > 1 ? ' ' : '') + items[index];
            input.value = pieces.join(',') + ', ';
            hide();
            input.focus();
        }

        input.addEventListener('input', render);
        // Se registra antes que los demás manejadores del campo: si la lista está abierta,
        // Enter/Tab/Esc actúan sobre la lista y no llegan a guardar o cerrar el editor.
        input.addEventListener('keydown', (event) => {
            if (list.hidden) return;
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                active = (active + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
                paint();
            } else if (event.key === 'Enter' || event.key === 'Tab') {
                event.preventDefault();
                event.stopImmediatePropagation();
                pick(active);
            } else if (event.key === 'Escape') {
                event.preventDefault();
                event.stopImmediatePropagation();
                hide();
            }
        });
        // mousedown en vez de click: así el campo no pierde el foco antes de elegir
        list.addEventListener('mousedown', (event) => {
            const option = event.target.closest('li');
            if (!option) return;
            event.preventDefault();
            pick(Number(option.dataset.index));
        });
        input.addEventListener('blur', () => setTimeout(hide, 150));

        return { hide, isOpen: () => !list.hidden };
    }

    return { attach };
})();
