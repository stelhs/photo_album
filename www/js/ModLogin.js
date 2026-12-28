import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'


/**
 * Login page (#login): the login and the password form; after a
 *  successful login the user goes to the albums tree.
 */
export class ModLogin extends ModuleBase {
    constructor(ui) {
        super(ui, 'login');
    }

    async html(args) {
        const tpl = this.ui.tplOpen('mod_login.html')
        tpl.assign()
        return tpl.result()
    }

    async onLoginBtn() {
        let login = $$('login_input').value
        let password = $$('password_input').value
        try {
            const resp = await this.ui.requestPost('/api/login',
                                                  {'login': login,
                                                   'password': password})
            this.ui.userInfo = resp['userInfo']
        } catch (err) {
            switch(true) {
            case err instanceof Ui.NetworkError:
                switch (err.errCode) {
                case 'userCredentialsErr':
                    this.errorMsgShow("Неверный логин или пароль")
                    break;
                default:
                    // 18.1: the server tells why (too many attempts)
                    this.errorMsgShow(err.message || String(err))
                }
                return;
            default: throw err;
            }
        }
        // 17.9: the requests made before the login are not applied
        this.ui.authSeq += 1
        // 24.9: the login form is not left in the history: Back from the
        // albums does not return to the form with the password
        // 24.11: an address asked for before the login (a link to a
        // photo) is opened right away
        this.ui.redirect(this.ui.loginTarget(), true)
    }

    async onLogoutBtn() {
        try {
            await this.ui.requestGet('/api/logout')
        } catch (err) {
        }
        this.ui.userInfo = null
        this.ui.authSeq += 1
        this.ui.redirect("login", true)
    }

    errorMsgShow(msg) {
        const loginDiv = $$('login_error')
        const msgBoxDiv = $$('login_error_msg_box')
        msgBoxDiv.innerHTML = escapeHtml(msg)
        loginDiv.className = 'error_msg visible'
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'loginBtn':
            return this.onLoginBtn()
        case 'logout':
            return this.onLogoutBtn()
        }
    }

    eventHandler(type, data) {}
}
