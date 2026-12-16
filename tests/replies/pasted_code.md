I'll create a C++ file with the Dijkstra's algorithm implementation. This will be a standalone file that includes the complete algorithm with a simple example.

```cpp
// dijkstra.cpp - Implementation of Dijkstra's algorithm for shortest path in a graph

#include <iostream>
#include <vector>
#include <list>
#include <map>
#include <set>
#include <algorithm>
#include <climits>

using namespace std;

// Structure to represent an edge in the graph
struct Edge {
    int destination;
    int weight;
    
    Edge(int d, int w) : destination(d), weight(w) {}
};

// Structure to represent a graph node with its neighbors
struct GraphNode {
    int node;
    vector<Edge> edges;
    
    GraphNode(int n) : node(n) {}
};

// Dijkstra's algorithm to find shortest path from source to all other nodes
class Dijkstra {
private:
    map<int, int> distances; // Distance from source to each node
    map<int, int> previous;   // Previous node in the shortest path
    set<int> visited;        // Set of visited nodes
    
    // Helper function to find the node with minimum distance that hasn't been visited
    int findMinDistanceNode() {
        int minDist = INT_MAX;
        int minNode = -1;
        
        for (auto it = distances.begin(); it != distances.end(); ++it) {
            if (!visited.count(it->first) && it->second < minDist) {
                minDist = it->second;
                minNode = it->first;
            }
        }
        
        return minNode;
    }
    
    // Helper function to update distances and previous nodes
    void updateDistances(int u, const vector<vector<Edge>>& graph) {
        for (const Edge& edge : graph[u]) {
            int v = edge.destination;
            int w = edge.weight;
            
            if (distances.find(v) == distances.end() || distances[v] > distances[u] + w) {
                distances[v] = distances[u] + w;
                previous[v] = u;
            }
        }
    }
    
public:
    // Constructor that initializes the graph
    Dijkstra() {
        distances.clear();
        previous.clear();
        visited.clear();
    }
    
    // Function to initialize the graph and run Dijkstra's algorithm
    void run(int source, const vector<vector<Edge>>& graph, int n) {
        // Initialize distances to infinity
        for (int i = 0; i < n; ++i) {
            distances[i] = INT_MAX;
        }
        distances[source] = 0;
        
        // Run Dijkstra's algorithm
        while (!visited.size() < n) {
            int u = findMinDistanceNode();
            if (u == -1) break;
            
            visited.insert(u);
            
            updateDistances(u, graph);
        }
    }
    
    // Function to get the shortest path from source to destination
    vector<int> getShortestPath(int source, int destination) {
        vector<int> path;
        
        if (source == destination) {
            path.push_back(source);
            return path;
        }
        
        int current = destination;
        while (current != source && previous.find(current) != previous.end()) {
            path.push_back(current);
            current = previous[current];
        }
        
        if (current != source) {
            return vector<int>(); // No path found
        }
        
        path.push_back(source);
        reverse(path.begin(), path.end());
        
        return path;
    }
    
    // Function to get the distance from source to destination
    int getDistance(int source, int destination) {
        if (distances.find(destination) != distances.end()) {
            return distances[destination];
        }
        return -1; // No path found
    }
};

// Example usage and demonstration
int main() {
    // Example graph with 5 nodes (0 to 4)
    // Edges: (0,1,3), (0,2,1), (1,2,2), (1,3,4), (2,3,5), (3,4,1)
    int n = 5;
    
    vector<vector<Edge>> graph(n);
    
    // Add edges to the graph
    graph[0].push_back(Edge(1, 3));
    graph[0].push_back(Edge(2, 1));
    graph[1].push_back(Edge(2, 2));
    graph[1].push_back(Edge(3, 4));
    graph[2].push_back(Edge(3, 5));
    graph[3].push_back(Edge(4, 1));
    
    // Run Dijkstra's algorithm from node 0
    Dijkstra dijkstra;
    dijkstra.run(0, graph, n);
    
    // Display results
    cout << "Shortest distances from node 0:" << endl;
    for (int i = 0; i < n; ++i) {
        int dist = dijkstra.getDistance(0, i);
        if (dist != -1) {
            cout << "Node " << i << ": " << dist << endl;
        } else {
            cout << "Node " << i << ": No path" << endl;
        }
    }
    
    // Show shortest path from 0 to 4
    cout << "\nShortest path from node 0 to node 4:" << endl;
    vector<int> path = dijkstra.getShortestPath(0, 4);
    if (!path.empty()) {
        cout << "Path: ";
        for (int node : path) {
            cout << node << " ";
        }
        cout << endl;
        cout << "Distance: " << dijkstra.getDistance(0, 4) << endl;
    } else {
        cout << "No path found from node 0 to node 4" << endl;
    }
    
    return 0;
}
```

This implementation includes:

1. A complete Dijkstra's algorithm that finds the shortest path from a source node to all other nodes in a weighted graph
2. A graph representation using adjacency lists
3. Distance tracking and path reconstruction functionality
4. A simple example with 5 nodes and their connections
5. Clear comments explaining each part of the code

The algorithm works by:
1. Initializing distances to infinity (except for the source node which is 0)
2. Finding the node with the minimum distance that hasn't been visited yet
3. Updating the distances to all its neighbors
4. Repeating until all nodes are processed
5. Reconstructing the shortest path from source to destination

To compile and run this code, you would use:
```bash
g++ dijkstra.cpp -o dijkstra
./dijkstra
```