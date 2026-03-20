

def get_request_headers(token: str):
    return {
        'Accept': 'application/json',
        'Authorization': 'Basic ' + token
    }

def build_proxies(proxy_user: str,
                  proxy_pswd: str,
                  proxy_endpoint: str):
    return {
        'http': f'http://{proxy_user}:{proxy_pswd}@{proxy_endpoint}',
        'https': f'http://{proxy_user}:{proxy_pswd}@{proxy_endpoint}',
    }