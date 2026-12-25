import requests, simplejson, json


class HttpClient():
    """The HTTP client of the project libraries.

    A small wrapper over http.client for the outgoing requests of the
    project (GET and POST with optional TLS and client certificates);
    used when a service has to talk to another HTTP endpoint.
    """
    class Error(Exception):
        pass

    class ConnError(Error):
        pass

    class RespError(Error):
        pass

    class ParseError(Error):
        pass

    class SslError(Error):
        pass

    def name(s):
        return s._name


    def __init__(s, name, host, port, keepAlive = False,
                 serverCertFile=None, clientCertFile=None, clientKeyFile=None):
        """Creates the object.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            host (str): the address to listen on ("0.0.0.0" is every interface)
            port (int): the TCP port to listen on
            keepAlive (bool): True to keep the connection open for the next
                              request
            serverCertFile (str): the PEM file with the server certificate
            clientCertFile (str or None): the PEM file with the client
                                          certificate (mutual TLS)
            clientKeyFile (str or None): the PEM file with the private key of
                                         the client certificate
        """
        s._host = host
        s._port = port
        s._name = name
        s.serverCertFile = serverCertFile
        s.clientCertFile = clientCertFile
        s.clientKeyFile = clientKeyFile
        s.session = None
        if keepAlive:
            s.session = requests.Session()
            if serverCertFile:
                s.session.verify = serverCertFile
            if clientCertFile:
                s.session.cert = (clientCertFile, clientKeyFile)


    def mkUrl(s, op):
        """Returns the mk url.

        Args:
            op (str): the operation: the name of the redirect or of the check
        Returns:
            str: the mk url
        """
        return "%s://%s:%s/%s" % ('https' if s.serverCertFile else 'http',
                                  s._host, s._port, op)


    def reqGet(s, op, args = {}):
        """Returns the req get.

        Args:
            op (str): the operation: the name of the redirect or of the check
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
        Returns:
            HttpClient.Response: the req get
        """
        try:
            if s.session:
                r = s.session.get(url = s.mkUrl(op), params = args)
            else:
                r = requests.get(url = s.mkUrl(op), params = args,
                                 cert=(s.clientCertFile, s.clientKeyFile),
                                 verify=s.serverCertFile)
            resp = r.json()
            if resp['status'] != 'ok' and resp['reason']:
                raise HttpClient.RespError("Request '%s' to %s return response with error: %s" % (
                                           op, s._name, resp['reason']))
            return resp
        except requests.exceptions.SSLError as e:
            raise HttpClient.SslError("Ssl error: %s" % e) from e
        except requests.RequestException as e:
            raise HttpClient.ConnError("Request '%s' to %s fails: %s" % (
                                       op, s._name, e)) from e
        except simplejson.errors.JSONDecodeError as e:
            raise HttpClient.ParseError("Response for '%s' from %s parse error: %s. Response: %s" % (
                                       op, s._name, e, r.content)) from e
        except KeyError as e:
            raise HttpClient.ParseError("Request '%s' to %s return incorrect json: %s" % (
                                       op, s._name, r.content)) from e


    def reqPost(s, op, data, args = {}, isJson=False):
        """Returns the req post.

        Args:
            op (str): the operation: the name of the redirect or of the check
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            isJson (bool): True when the text is JSON
        Returns:
            HttpClient.Response: the req post
        """
        if isJson:
            data = json.dumps(data)
        try:
            if s.session:
                r = s.session.post(url=s.mkUrl(op), data=data, timeout=40, params = args,
                              headers={'Content-Type': 'application/x-www-form-urlencoded'})
            else:
                r = requests.post(url=s.mkUrl(op), data=data, timeout=40, params = args,
                              headers={'Content-Type': 'application/x-www-form-urlencoded'},
                              verify=s.serverCertFile,
                              cert=(s.clientCertFile, s.clientKeyFile))
            resp = r.json()
            if resp['status'] != 'ok' and resp['reason']:
                raise HttpClient.RespError("Request '%s' to %s return response with error: %s" % (
                                op, s._name, resp['reason']))
            return resp
        except requests.exceptions.SSLError as e:
            raise HttpClient.SslError("Ssl error: %s" % e) from e
        except requests.RequestException as e:
            raise HttpClient.ConnError('Request "%s" error: %s' % (op, e)) from e
        except simplejson.errors.JSONDecodeError as e:
            raise HttpClient.ParseError("Response for '%s' from %s parse error: %s. Response: %s" % (
                                       op, s._name, e, r.content)) from e
        except KeyError as e:
            raise HttpClient.ParseError('Request "%s" error: Key %s is absent in responce' % (
                                       op, e)) from e


    def close(s):
        """Closes the object.
        """
        if s.session:
            s.session.close()


    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
