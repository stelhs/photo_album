
export class ModuleBase {
    static Error = class extends Error {}

    constructor(ui, name, menuName=null) {
        this.ui = ui
        this._name = name
        this._menuName = menuName
    }

    name() {
        return this._name
    }

    menuName() {
        return this._menuName
    }

    eventHandler(type, data) {}

    uiEventHandler(evType, evData={}) {}
}

